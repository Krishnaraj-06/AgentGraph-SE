from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, text

from app.api.deps import get_workspace_member
from app.db.postgres import get_db
from app.models.engineering import GraphBuildJob, Project
from app.schemas.project import ProjectCreateRequest, ProjectResponse
from app.graph.service import GraphConstructionService
from app.api.deps import get_workspace_member

router = APIRouter(prefix="/workspaces/{workspace_slug}/projects", tags=["projects"])


@router.get("", response_model=list[ProjectResponse])
async def list_projects(
    workspace_slug: str,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    workspace, _ = member_info
    result = await db.execute(select(Project).where(Project.workspace_id == workspace.id))
    return result.scalars().all()


@router.post("", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
async def create_project(
    workspace_slug: str,
    body: ProjectCreateRequest,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    workspace, _ = member_info
    data = body.model_dump()
    if data.get("github_repo_full_name"):
        import re
        repo_name = data["github_repo_full_name"].strip()
        if "github.com/" in repo_name:
            match = re.search(r"github\.com/([^/]+/[^/\?#]+)", repo_name)
            if match:
                repo_name = match.group(1)
        data["github_repo_full_name"] = repo_name.rstrip("/").removesuffix(".git")
    project = Project(workspace_id=workspace.id, **data)
    db.add(project)
    await db.flush()
    return project


@router.get("/{project_id}", response_model=ProjectResponse)
async def get_project(
    workspace_slug: str,
    project_id: str,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    workspace, _ = member_info
    result = await db.execute(
        select(Project).where(Project.id == project_id, Project.workspace_id == workspace.id)
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@router.delete("/{project_id}")
async def delete_project(
    workspace_slug: str,
    project_id: str,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    workspace, _ = member_info
    result = await db.execute(
        select(Project).where(Project.id == project_id, Project.workspace_id == workspace.id)
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:project_id, 2))"),
        {"project_id": str(project.id)},
    )
    active_job_result = await db.execute(
        select(GraphBuildJob)
        .where(
            GraphBuildJob.project_id == project.id,
            GraphBuildJob.status.in_(("queued", "running")),
        )
        .limit(1)
    )
    if active_job_result.scalar_one_or_none():
        raise HTTPException(
            status_code=409,
            detail="Cannot delete this project while a graph build is running.",
        )

    try:
        await GraphConstructionService(db).delete_project_graph(str(project.id))
    except Exception:
        # Proceed deleting relational project data even if Neo4j is temporarily unavailable
        pass

    await db.delete(project)
    await db.flush()
    return {"id": str(project.id), "status": "deleted"}
