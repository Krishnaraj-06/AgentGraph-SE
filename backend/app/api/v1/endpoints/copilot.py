"""
Copilot API endpoints — AI-driven Software Engineering Copilot reasoning.
"""

from datetime import datetime, timezone
import json
import uuid
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.copilot_orchestrator import CopilotOrchestrator
from app.api.deps import get_workspace_member
from app.core.logging import get_logger
from app.db.postgres import get_db
from app.graph.insights import resolve_contributor_identities
from app.models.engineering import (
    Commit,
    ContributorIdentityMatch,
    GraphBuildJob,
    Issue,
    Project,
    PullRequest,
)
from app.schemas.copilot import (
    CopilotChatRequest,
    CopilotChatResponse,
    CopilotProjectContext,
)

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
    Reasons across unified Project Intelligence (Overview, Timeline, People,
    GitHub Health, Next Steps, Explorer Graph) plus Git, Jira, and Neo4j.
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
    Get fast, deduplicated telemetry and merged contributor context for all projects
    in this workspace.
    """
    workspace, _ = member_info
    p_res = await db.execute(
        select(Project).where(Project.workspace_id == workspace.id)
    )
    projects = list(p_res.scalars().all())
    if not projects:
        return []

    project_ids = [p.id for p in projects]

    jobs_res = await db.execute(
        select(GraphBuildJob)
        .where(GraphBuildJob.project_id.in_(project_ids))
        .order_by(GraphBuildJob.project_id, GraphBuildJob.created_at.desc())
    )
    latest_job_by_project: dict[uuid.UUID, GraphBuildJob] = {}
    for job in jobs_res.scalars().all():
        if job.project_id not in latest_job_by_project:
            latest_job_by_project[job.project_id] = job

    # Deduplicated commit counts per project using distinct SHA
    commit_counts_res = await db.execute(
        select(Commit.project_id, func.count(func.distinct(Commit.sha)).label("cnt"))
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

    # Load commits/PRs/matches in bulk so merged top_contributors match People view
    all_commits_res = await db.execute(
        select(Commit).where(Commit.project_id.in_(project_ids))
    )
    commits_by_proj: dict[uuid.UUID, list[Commit]] = {pid: [] for pid in project_ids}
    for c in all_commits_res.scalars().all():
        commits_by_proj[c.project_id].append(c)

    all_prs_res = await db.execute(
        select(PullRequest).where(PullRequest.project_id.in_(project_ids))
    )
    prs_by_proj: dict[uuid.UUID, list[PullRequest]] = {pid: [] for pid in project_ids}
    for pr in all_prs_res.scalars().all():
        prs_by_proj[pr.project_id].append(pr)

    all_matches_res = await db.execute(
        select(ContributorIdentityMatch).where(
            ContributorIdentityMatch.project_id.in_(project_ids)
        )
    )
    matches_by_proj: dict[uuid.UUID, list[ContributorIdentityMatch]] = {
        pid: [] for pid in project_ids
    }
    for m in all_matches_res.scalars().all():
        matches_by_proj[m.project_id].append(m)

    now_utc = datetime.now(timezone.utc)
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
                for k in [
                    "projects",
                    "developers",
                    "commits",
                    "files",
                    "branches",
                    "pull_requests",
                    "issues",
                ]
            )
            total_rels = build_stats.get("relationships", 0)

        p_commits = commits_by_proj.get(p.id, [])
        p_prs = prs_by_proj.get(p.id, [])
        identities = resolve_contributor_identities(
            p_commits, p_prs, matches=matches_by_proj.get(p.id), now=now_utc
        )
        merged_names = [c["name"] for c in identities["all_contributors"]]

        unique_c_cnt = commit_counts.get(p.id, 0)
        pr_cnt = pr_counts.get(p.id, 0)
        issue_cnt = issue_counts.get(p.id, 0)

        # Synced repos expose live Explorer Graph even before Neo4j job is run
        if total_nodes == 0 and (unique_c_cnt > 0 or pr_cnt > 0 or issue_cnt > 0):
            total_nodes = len(merged_names) + unique_c_cnt + pr_cnt + issue_cnt
            graph_available = True
        else:
            graph_available = bool(
                (job and job.status == "completed" and total_nodes > 0)
                or total_nodes > 0
            )

        sample_prompts = [
            f"Give me an overview of {p.name} and what we should do next",
            f"Who is working on what in {p.name}, and who knows which area?",
            f"How is GitHub health and branch protection for {p.name}?",
            f"Show the timeline of themes and features built in {p.name}",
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
                total_commits=unique_c_cnt,
                total_pull_requests=pr_cnt,
                total_issues=issue_cnt,
                top_contributors=merged_names[:8],
                sample_prompts=sample_prompts,
            )
        )

    return contexts
