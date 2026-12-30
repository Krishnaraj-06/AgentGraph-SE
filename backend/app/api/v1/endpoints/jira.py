import json
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_workspace_member
from app.db.postgres import get_db
from app.ingestion.jira_client import JiraClient
from app.ingestion.jira_ingestion import JiraIngestionService
from app.models.engineering import Issue, Project
from app.models.workspace import Integration
from app.schemas.jira import (
    JiraConnectRequest,
    JiraLinkProjectRequest,
    JiraManualIssueOut,
    JiraManualIssueRequest,
    JiraSyncResponse,
    is_public_jira_site,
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


def _integration_meta(integration: Integration) -> dict[str, Any]:
    try:
        meta = json.loads(integration.meta or "{}")
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=500, detail="Jira integration settings are invalid.") from exc
    if not isinstance(meta, dict) or not meta.get("site_url"):
        raise HTTPException(status_code=500, detail="Jira integration settings are incomplete.")
    is_public = bool(meta.get("public_mode")) or (
        is_public_jira_site(str(meta["site_url"])) and not (integration.access_token or "").strip()
    )
    if not is_public and not meta.get("email"):
        raise HTTPException(status_code=500, detail="Jira integration settings are incomplete.")
    return {
        "site_url": str(meta["site_url"]).rstrip("/"),
        "email": str(meta.get("email") or ""),
        "public_mode": is_public,
    }


async def _upsert_jira_integration(
    db: AsyncSession,
    workspace_id,
    *,
    site_url: str,
    email: str,
    api_token: str,
    public_mode: bool,
    account_label: str,
) -> Integration:
    integration = await _get_integration(db, workspace_id)
    meta = json.dumps(
        {
            "site_url": site_url,
            "email": email,
            "public_mode": public_mode,
        }
    )
    if integration:
        integration.access_token = api_token
        integration.external_id = account_label
        integration.meta = meta
        integration.is_active = True
    else:
        integration = Integration(
            workspace_id=workspace_id,
            provider="jira",
            external_id=account_label,
            access_token=api_token,
            meta=meta,
            is_active=True,
        )
        db.add(integration)
    await db.flush()
    return integration


def _serialize_jira_issue(issue: Issue) -> JiraManualIssueOut:
    return JiraManualIssueOut(
        id=str(issue.id),
        issue_key=issue.issue_key,
        summary=issue.summary,
        description=issue.description,
        status=issue.status,
        priority=issue.priority,
        issue_type=getattr(issue, "issue_type", None),
        assignee=issue.assignee,
        reporter=issue.reporter,
        sprint_name=getattr(issue, "sprint_name", None),
        epic_key=getattr(issue, "epic_key", None),
        epic_summary=getattr(issue, "epic_summary", None),
        story_points=getattr(issue, "story_points", None),
        is_closed=issue.is_closed,
        url=issue.url,
    )


@router.post("/connect")
async def connect_jira(
    workspace_slug: str,
    body: JiraConnectRequest,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    workspace, _ = member_info
    client = JiraClient(
        body.site_url,
        body.email,
        body.api_token,
        public_mode=body.public_mode,
    )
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

    account_label = (
        f"Public Jira ({body.site_url})"
        if body.public_mode
        else (user.get("emailAddress") or body.email or user.get("displayName") or body.site_url)
    )
    integration = await _upsert_jira_integration(
        db,
        workspace.id,
        site_url=body.site_url,
        email=body.email,
        api_token=body.api_token,
        public_mode=body.public_mode,
        account_label=account_label,
    )
    return {
        "connected": True,
        "account": integration.external_id,
        "site_url": body.site_url,
        "public_mode": body.public_mode,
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
        "public_mode": meta["public_mode"],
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
    site_url: str
    email = ""
    api_token = ""
    public_mode = False

    if body.site_url and is_public_jira_site(body.site_url):
        site_url = body.site_url
        public_mode = True
    elif integration:
        meta = _integration_meta(integration)
        site_url = body.site_url or meta["site_url"]
        email = meta["email"]
        api_token = integration.access_token or ""
        public_mode = meta["public_mode"]
        if not public_mode and not api_token:
            raise HTTPException(status_code=400, detail="Connect Jira before linking a private Jira project.")
    else:
        raise HTTPException(
            status_code=400,
            detail="Connect Jira in Settings or specify a supported public Jira site (e.g. https://issues.apache.org/jira).",
        )

    client = JiraClient(site_url, email, api_token, public_mode=public_mode)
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

    if public_mode and (not integration or _integration_meta(integration)["site_url"] != site_url):
        await _upsert_jira_integration(
            db,
            workspace.id,
            site_url=site_url,
            email="",
            api_token="",
            public_mode=True,
            account_label=f"Public Jira ({site_url})",
        )

    project.jira_project_key = jira_project["key"]
    await db.flush()
    from app.agents.project_intelligence import invalidate_project_intelligence_cache

    invalidate_project_intelligence_cache(project.id)
    return {
        "project_id": str(project.id),
        "jira_project_key": project.jira_project_key,
        "site_url": site_url,
        "public_mode": public_mode,
    }


@router.post("/sync/{project_id}", response_model=JiraSyncResponse)
async def sync_jira_project(
    workspace_slug: str,
    project_id: str,
    site_url: str | None = Query(default=None),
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

    from app.api.v1.endpoints.github import resolve_public_jira_site_for_project

    integration = await _get_integration(db, workspace.id)
    public_fallback = resolve_public_jira_site_for_project(project)
    resolved_site_url = ""
    email = ""
    api_token = ""
    public_mode = False

    if site_url and is_public_jira_site(site_url):
        resolved_site_url = site_url.rstrip("/")
        public_mode = True
    elif integration:
        meta = _integration_meta(integration)
        resolved_site_url = meta["site_url"]
        email = meta["email"]
        api_token = integration.access_token or ""
        public_mode = meta["public_mode"]
        if not public_mode and not api_token:
            if public_fallback:
                resolved_site_url = public_fallback
                public_mode = True
            else:
                raise HTTPException(status_code=400, detail="Connect Jira before syncing issues.")
    elif public_fallback:
        resolved_site_url = public_fallback
        public_mode = True
    else:
        raise HTTPException(status_code=400, detail="Connect Jira before syncing issues.")

    client = JiraClient(resolved_site_url, email, api_token, public_mode=public_mode)
    try:
        issue_count = await JiraIngestionService(db).ingest(project, client)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            status_code=502,
            detail="Jira issue sync failed. Check project access and try again.",
        ) from exc
    except httpx.RequestError as exc:
        raise HTTPException(status_code=502, detail="Could not reach Jira while syncing issues.") from exc
    finally:
        await client.close()

    if public_mode and not integration:
        integration = await _upsert_jira_integration(
            db,
            workspace.id,
            site_url=resolved_site_url,
            email="",
            api_token="",
            public_mode=True,
            account_label=f"Public Jira ({resolved_site_url})",
        )
    if integration:
        integration.synced_at = datetime.now(UTC)

    from app.agents.project_intelligence import invalidate_project_intelligence_cache

    invalidate_project_intelligence_cache(project.id)
    return JiraSyncResponse(
        project_id=str(project.id),
        issues_ingested=issue_count,
        site_url=resolved_site_url,
        public_mode=public_mode,
    )


@router.get("/projects/{project_id}/issues", response_model=list[JiraManualIssueOut])
async def list_project_jira_issues(
    workspace_slug: str,
    project_id: str,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    workspace, _ = member_info
    project = (
        await db.execute(
            select(Project).where(
                Project.id == project_id,
                Project.workspace_id == workspace.id,
            )
        )
    ).scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")

    issues = (
        await db.execute(
            select(Issue)
            .where(Issue.project_id == project.id, Issue.source == "jira")
            .order_by(Issue.updated_at.desc().nullslast(), Issue.created_at.desc().nullslast())
            .limit(100)
        )
    ).scalars().all()
    return [_serialize_jira_issue(issue) for issue in issues]


@router.post("/projects/{project_id}/manual-issue", response_model=JiraManualIssueOut)
async def upsert_manual_jira_issue(
    workspace_slug: str,
    project_id: str,
    body: JiraManualIssueRequest,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    workspace, _ = member_info
    project = (
        await db.execute(
            select(Project).where(
                Project.id == project_id,
                Project.workspace_id == workspace.id,
            )
        )
    ).scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")

    now = datetime.now(UTC)
    external_id = f"manual:{body.issue_key}"
    existing = (
        await db.execute(
            select(Issue).where(
                Issue.project_id == project.id,
                Issue.source == "jira",
                Issue.external_id == external_id,
            )
        )
    ).scalar_one_or_none()

    closed = bool(
        body.is_closed
        or body.status.strip().lower() in {"done", "closed", "resolved", "complete", "completed"}
    )
    fields = {
        "issue_key": body.issue_key,
        "summary": body.summary,
        "description": (body.description or "").strip() or None,
        "status": body.status.strip()[:80],
        "priority": (body.priority or "").strip()[:80] or None,
        "issue_type": (body.issue_type or "").strip()[:80] or None,
        "assignee": (body.assignee or "").strip()[:255] or None,
        "reporter": (body.reporter or "").strip()[:255] or "Workspace User",
        "sprint_name": (body.sprint_name or "").strip()[:200] or None,
        "epic_key": body.epic_key,
        "epic_summary": (body.epic_summary or "").strip()[:500] or None,
        "story_points": body.story_points,
        "is_closed": closed,
        "updated_at": now,
    }
    if existing:
        for k, v in fields.items():
            setattr(existing, k, v)
        issue = existing
    else:
        issue = Issue(
            project_id=project.id,
            source="jira",
            external_id=external_id,
            created_at=now,
            **fields,
        )
        db.add(issue)

    if not project.jira_project_key:
        project.jira_project_key = body.issue_key.split("-", 1)[0]

    await db.flush()
    from app.agents.project_intelligence import invalidate_project_intelligence_cache

    invalidate_project_intelligence_cache(project.id)
    return _serialize_jira_issue(issue)


@router.delete("/projects/{project_id}/issues/{issue_id}")
async def delete_manual_jira_issue(
    workspace_slug: str,
    project_id: str,
    issue_id: str,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    workspace, _ = member_info
    project = (
        await db.execute(
            select(Project).where(
                Project.id == project_id,
                Project.workspace_id == workspace.id,
            )
        )
    ).scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")

    issue = (
        await db.execute(
            select(Issue).where(
                Issue.id == issue_id,
                Issue.project_id == project.id,
                Issue.source == "jira",
            )
        )
    ).scalar_one_or_none()
    if not issue:
        raise HTTPException(status_code=404, detail="Jira issue not found.")
    if not issue.external_id.startswith("manual:"):
        raise HTTPException(status_code=400, detail="Only manually added Jira tickets can be deleted individually.")

    await db.delete(issue)
    await db.flush()
    from app.agents.project_intelligence import invalidate_project_intelligence_cache

    invalidate_project_intelligence_cache(project.id)
    return {"deleted": True, "id": issue_id}
