"""
Copilot API endpoints — AI-driven Software Engineering Copilot reasoning.
"""

import json
import uuid
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func

from app.db.postgres import get_db
from app.models.engineering import Project, Commit, PullRequest, Issue, GraphBuildJob
from app.agents.copilot_orchestrator import CopilotOrchestrator
from app.schemas.copilot import (
    CopilotChatRequest,
    CopilotChatResponse,
    CopilotProjectContext,
)
from app.api.deps import get_workspace_member
from app.core.logging import get_logger

router = APIRouter(prefix="/workspaces/{workspace_slug}/copilot", tags=["copilot"])
logger = get_logger(__name__)


@router.post("/chat", response_model=CopilotChatResponse)
async def copilot_chat(
    workspace_slug: str,
    request: CopilotChatRequest,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    """
    Query the AI Engineering Copilot.
    Reasons across PostgreSQL telemetry, Git repositories, Jira sprint issues,
    and the Neo4j Knowledge Graph.
    """
    workspace, _ = member_info
    orchestrator = CopilotOrchestrator(db)
    try:
        response = await orchestrator.answer(
            workspace_id=workspace.id,
            request=request,
        )
        return response
    except Exception as exc:
        logger.exception("Copilot reasoning error: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Copilot reasoning failed: {str(exc)}",
        )


@router.get("/context", response_model=list[CopilotProjectContext])
async def get_copilot_projects_context(
    workspace_slug: str,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    """
    Get fast telemetry and graph context summary for all projects in this workspace.
    Optimized to return in ~15ms via batched relational queries.
    """
    workspace, _ = member_info
    p_res = await db.execute(
        select(Project).where(Project.workspace_id == workspace.id)
    )
    projects = p_res.scalars().all()
    if not projects:
        return []

    project_ids = [p.id for p in projects]

    # Batched jobs lookup (single query)
    jobs_res = await db.execute(
        select(GraphBuildJob)
        .where(GraphBuildJob.project_id.in_(project_ids))
        .order_by(GraphBuildJob.project_id, GraphBuildJob.created_at.desc())
    )
    latest_job_by_project: dict[uuid.UUID, GraphBuildJob] = {}
    for job in jobs_res.scalars().all():
        if job.project_id not in latest_job_by_project:
            latest_job_by_project[job.project_id] = job

    # Batched entity counts (3 single queries)
    commit_counts_res = await db.execute(
        select(Commit.project_id, func.count().label("cnt"))
        .where(Commit.project_id.in_(project_ids))
        .group_by(Commit.project_id)
    )
    commit_counts = {row[0]: row[1] for row in commit_counts_res.fetchall()}

    pr_counts_res = await db.execute(
        select(PullRequest.project_id, func.count().label("cnt"))
        .where(PullRequest.project_id.in_(project_ids))
        .group_by(PullRequest.project_id)
    )
    pr_counts = {row[0]: row[1] for row in pr_counts_res.fetchall()}

    issue_counts_res = await db.execute(
        select(Issue.project_id, func.count().label("cnt"))
        .where(Issue.project_id.in_(project_ids))
        .group_by(Issue.project_id)
    )
    issue_counts = {row[0]: row[1] for row in issue_counts_res.fetchall()}

    contexts: list[CopilotProjectContext] = []

    for p in projects:
        project_id_str = str(p.id)
        job = latest_job_by_project.get(p.id)
        build_stats = json.loads(job.stats) if job and job.stats else None

        total_nodes = 0
        total_rels = 0
        if build_stats:
            total_nodes = sum(
                build_stats.get(k, 0)
                for k in ["projects", "developers", "commits", "files", "branches", "pull_requests", "issues"]
            )
            total_rels = build_stats.get("relationships", 0)

        graph_available = (job and job.status == "completed" and total_nodes > 0) or False

        sample_prompts = [
            f"What is in {p.name}'s knowledge graph?",
            f"Who are the top contributors on {p.name}?",
            f"Are there any open blockers or risks in {p.name}?",
            f"Show recent commits and modified files in {p.name}",
        ]

        contexts.append(
            CopilotProjectContext(
                project_id=project_id_str,
                project_name=p.name,
                github_repo=p.github_repo_full_name,
                jira_project_key=p.jira_project_key,
                synced_at=p.synced_at,
                graph_available=graph_available,
                graph_nodes_count=total_nodes,
                graph_relationships_count=total_rels,
                total_commits=commit_counts.get(p.id, 0),
                total_pull_requests=pr_counts.get(p.id, 0),
                total_issues=issue_counts.get(p.id, 0),
                top_contributors=[],
                sample_prompts=sample_prompts,
            )
        )

    return contexts
