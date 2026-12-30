"""
Copilot API endpoints — AI-driven Software Engineering Copilot reasoning.
"""

import json
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.copilot_orchestrator import CopilotOrchestrator
from app.api.deps import get_workspace_member
from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.postgres import get_db
from app.graph.insights import resolve_contributor_identities
from app.ingestion.github_client import GitHubClient, GitHubRateLimitError
from app.models.engineering import (
    Commit,
    ContributorIdentityMatch,
    GraphBuildJob,
    Issue,
    Project,
    PullRequest,
)
from app.models.workspace import Integration
from app.schemas.copilot import (
    CopilotChatRequest,
    CopilotChatResponse,
    CopilotExecuteActionRequest,
    CopilotExecuteActionResponse,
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


@router.post("/execute-action", response_model=CopilotExecuteActionResponse)
async def execute_copilot_action(
    workspace_slug: str,
    request: CopilotExecuteActionRequest,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    """Execute a user-approved GitHub action (such as pushing a commit or opening a PR)."""
    workspace, user = member_info
    project = (
        await db.execute(
            select(Project).where(
                Project.id == request.project_id,
                Project.workspace_id == workspace.id,
            )
        )
    ).scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found.")
    if not project.github_repo_full_name:
        raise HTTPException(status_code=400, detail="Link a GitHub repository to this project before pushing.")

    clean_path = request.file_path.strip().lstrip("/")
    if not clean_path or ".." in clean_path.split("/"):
        raise HTTPException(status_code=400, detail="Provide a valid repository-relative file path.")
    commit_msg = request.commit_message.strip()
    if not commit_msg:
        raise HTTPException(status_code=400, detail="Commit message cannot be empty.")

    integration = (
        await db.execute(
            select(Integration).where(
                Integration.workspace_id == workspace.id,
                Integration.provider == "github",
                Integration.is_active.is_(True),
            )
        )
    ).scalar_one_or_none()
    token = (integration.access_token if integration else None) or (get_settings().GITHUB_TOKEN.strip() or None)
    if not token:
        raise HTTPException(
            status_code=400,
            detail="Connect a GitHub token with repo write permissions in Workspace Settings first.",
        )

    base_branch = (request.base_branch or project.default_branch or "main").strip()
    target_branch = (request.branch or base_branch).strip()

    client = GitHubClient(token)
    try:
        if request.create_branch and target_branch != base_branch:
            await client.create_branch(project.github_repo_full_name, target_branch, base_branch)

        push_res = await client.create_or_update_file(
            project.github_repo_full_name,
            clean_path,
            request.content,
            commit_msg,
            target_branch,
            existing_sha=request.existing_sha,
        )
        commit_obj = (push_res or {}).get("commit") or {}
        content_obj = (push_res or {}).get("content") or {}
        commit_sha = str(commit_obj.get("sha") or "")
        commit_url = commit_obj.get("html_url")
        file_url = content_obj.get("html_url")

        pr_number: int | None = None
        pr_url: str | None = None
        now_utc = datetime.now(UTC)

        if request.open_pr and target_branch != base_branch:
            pr_res = await client.create_pull_request(
                project.github_repo_full_name,
                title=request.pr_title or commit_msg.splitlines()[0][:120],
                body=f"Pushed via AgentGraph-SE Copilot.\n\n- Updated `{clean_path}`\n- Commit: `{commit_sha[:7]}`",
                head=target_branch,
                base=base_branch,
            )
            pr_number = pr_res.get("number")
            pr_url = pr_res.get("html_url")
            if pr_number:
                db.add(
                    PullRequest(
                        project_id=project.id,
                        number=int(pr_number),
                        title=pr_res.get("title") or commit_msg[:500],
                        body=pr_res.get("body") or "",
                        state="open",
                        author=(user.full_name or integration.external_id if integration else user.email) or "copilot",
                        base_branch=base_branch,
                        head_branch=target_branch,
                        review_count=0,
                        commit_shas=json.dumps([commit_sha] if commit_sha else []),
                        created_at=now_utc,
                        updated_at=now_utc,
                    )
                )

        if commit_sha:
            commit_author = (commit_obj.get("author") or {})
            author_name = (
                commit_author.get("name")
                or (user.full_name if user else None)
                or (integration.external_id if integration else None)
                or "Copilot"
            )
            author_email = commit_author.get("email") or (user.email if user else "")
            gh_login = integration.external_id if integration else None
            db.add(
                Commit(
                    project_id=project.id,
                    sha=commit_sha,
                    message=commit_msg,
                    author_name=author_name,
                    author_email=author_email,
                    author_login=gh_login,
                    branch=target_branch,
                    on_default_branch=(target_branch == base_branch),
                    parent_count=len(commit_obj.get("parents") or []),
                    committed_at=now_utc,
                    additions=max(1, len(request.content.splitlines())),
                    deletions=0,
                    changed_files=json.dumps([clean_path]),
                )
            )
        project.synced_at = now_utc
        await db.commit()
    except (ValueError, GitHubRateLimitError) as exc:
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        await db.rollback()
        logger.exception("Copilot execute-action failed: %s", exc)
        raise HTTPException(status_code=502, detail=f"GitHub push failed: {str(exc)}") from exc
    finally:
        await client.close()

    from app.agents.project_intelligence import invalidate_project_intelligence_cache

    invalidate_project_intelligence_cache(project.id)
    summary_msg = (
        f"Pushed commit {commit_sha[:7]} to {project.github_repo_full_name} "
        f"({target_branch}) updating {clean_path}."
    )
    if pr_number:
        summary_msg += f" Opened PR #{pr_number}."

    return CopilotExecuteActionResponse(
        success=True,
        message=summary_msg,
        project_id=str(project.id),
        repo_full_name=project.github_repo_full_name,
        branch=target_branch,
        commit_sha=commit_sha or None,
        commit_url=commit_url,
        file_path=clean_path,
        file_url=file_url,
        pr_number=pr_number,
        pr_url=pr_url,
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

    # Load lightweight identity columns instead of full commit diffs / PR bodies
    all_commits_res = await db.execute(
        select(
            Commit.project_id,
            Commit.author_name,
            Commit.author_email,
            Commit.author_login,
            Commit.committed_at,
        ).where(Commit.project_id.in_(project_ids))
    )
    commits_by_proj: dict[uuid.UUID, list[SimpleNamespace]] = {pid: [] for pid in project_ids}
    for row in all_commits_res.all():
        commits_by_proj[row.project_id].append(
            SimpleNamespace(
                author_name=row.author_name,
                author_email=row.author_email,
                author_login=row.author_login,
                committed_at=row.committed_at,
            )
        )

    all_prs_res = await db.execute(
        select(
            PullRequest.project_id,
            PullRequest.author,
            PullRequest.merged_at,
            PullRequest.updated_at,
            PullRequest.created_at,
        ).where(PullRequest.project_id.in_(project_ids))
    )
    prs_by_proj: dict[uuid.UUID, list[SimpleNamespace]] = {pid: [] for pid in project_ids}
    for row in all_prs_res.all():
        prs_by_proj[row.project_id].append(
            SimpleNamespace(
                author=row.author,
                merged_at=row.merged_at,
                updated_at=row.updated_at,
                created_at=row.created_at,
            )
        )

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

    now_utc = datetime.now(UTC)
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
