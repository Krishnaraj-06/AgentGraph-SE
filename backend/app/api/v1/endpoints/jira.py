import json
from datetime import datetime, timezone

import httpx
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_workspace_member
from app.db.postgres import get_db
from app.ingestion.jira_client import JiraClient
from app.ingestion.jira_ingestion import JiraIngestionService
from app.models.engineering import Project
from app.models.workspace import Integration
from app.schemas.jira import (
    JiraConnectRequest,
    JiraLinkProjectRequest,
    JiraSyncResponse,
)

router = APIRouter(prefix="/workspaces/{workspace_slug}/jira", tags=["jira"])


async def _get_integration(db: AsyncSession, workspace_id) -> Integration | None:
    result = await db.execute(
        select(Integration).where(
            Integration.workspace_id == workspace_id,
            Integration.provider == "jira",
            Integration.is_active.is_(True),
        )
    )
    return result.scalar_one_or_none()


def _integration_meta(integration: Integration) -> dict[str, str]:
    try:
        meta = json.loads(integration.meta or "{}")
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=500, detail="Jira integration settings are invalid.") from exc
    if not isinstance(meta, dict) or not meta.get("site_url") or not meta.get("email"):
        raise HTTPException(status_code=500, detail="Jira integration settings are incomplete.")
    return meta


@router.post("/connect")
async def connect_jira(
    workspace_slug: str,
    body: JiraConnectRequest,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    workspace, _ = member_info
    client = JiraClient(body.site_url, body.email, body.api_token)
    try:
        user = await client.get_current_user()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except httpx.HTTPStatusError as exc:
        raise HTTPException(status_code=400, detail="Could not validate Jira credentials or site URL.") from exc
    except httpx.RequestError as exc:
        raise HTTPException(status_code=502, detail="Could not reach the Jira site.") from exc
    finally:
        await client.close()

    integration = await _get_integration(db, workspace.id)
    meta = json.dumps({"site_url": body.site_url, "email": body.email})
    if integration:
        integration.access_token = body.api_token
        integration.external_id = user.get("emailAddress") or body.email
        integration.meta = meta
        integration.is_active = True
    else:
        integration = Integration(
            workspace_id=workspace.id,
            provider="jira",
            external_id=user.get("emailAddress") or body.email,
            access_token=body.api_token,
            meta=meta,
            is_active=True,
        )
        db.add(integration)
    await db.flush()
    return {
        "connected": True,
        "account": integration.external_id,
        "site_url": body.site_url,
    }


@router.get("/status")
async def jira_status(
    workspace_slug: str,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    workspace, _ = member_info
    integration = await _get_integration(db, workspace.id)
    if not integration:
        return {"connected": False}
    meta = _integration_meta(integration)
    return {
        "connected": True,
        "account": integration.external_id,
        "site_url": meta["site_url"],
    }


@router.post("/link-project")
async def link_jira_project(
    workspace_slug: str,
    body: JiraLinkProjectRequest,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    workspace, _ = member_info
    result = await db.execute(
        select(Project).where(
            Project.id == body.project_id,
            Project.workspace_id == workspace.id,
        )
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")

    integration = await _get_integration(db, workspace.id)
    if not integration or not integration.access_token:
        raise HTTPException(status_code=400, detail="Connect Jira before linking a Jira project.")
    meta = _integration_meta(integration)
    client = JiraClient(meta["site_url"], meta["email"], integration.access_token)
    try:
        jira_project = await client.get_project(body.jira_project_key.strip())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except httpx.HTTPStatusError as exc:
        raise HTTPException(status_code=400, detail="Jira project key was not found or is inaccessible.") from exc
    except httpx.RequestError as exc:
        raise HTTPException(status_code=502, detail="Could not reach the Jira site.") from exc
    finally:
        await client.close()

    project.jira_project_key = jira_project["key"]
    await db.flush()
    return {"project_id": str(project.id), "jira_project_key": project.jira_project_key}


@router.post("/sync/{project_id}", response_model=JiraSyncResponse)
async def sync_jira_project(
    workspace_slug: str,
    project_id: str,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    workspace, _ = member_info
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:project_id, 1))"),
        {"project_id": project_id},
    )
    result = await db.execute(
        select(Project).where(
            Project.id == project_id,
            Project.workspace_id == workspace.id,
        )
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    if not project.jira_project_key:
        raise HTTPException(status_code=400, detail="Link a Jira project key before syncing.")

    integration = await _get_integration(db, workspace.id)
    if not integration or not integration.access_token:
        raise HTTPException(status_code=400, detail="Connect Jira before syncing issues.")
    meta = _integration_meta(integration)
    client = JiraClient(meta["site_url"], meta["email"], integration.access_token)
    try:
        issue_count = await JiraIngestionService(db).ingest(project, client)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except httpx.HTTPStatusError as exc:
        raise HTTPException(status_code=502, detail="Jira issue sync failed. Check project access and try again.") from exc
    except httpx.RequestError as exc:
        raise HTTPException(status_code=502, detail="Could not reach Jira while syncing issues.") from exc
    finally:
        await client.close()

    integration.synced_at = datetime.now(timezone.utc)
    return JiraSyncResponse(project_id=str(project.id), issues_ingested=issue_count)
