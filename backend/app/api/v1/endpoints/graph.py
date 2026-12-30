"""
Graph API endpoints — trigger graph construction and query the knowledge graph.
"""

import asyncio
import json
import logging
import time
from datetime import datetime, timezone
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import delete, select, text

from app.core.config import get_settings
from app.core.llm import get_llm_provider
from app.db.postgres import AsyncSessionLocal, get_db
from app.ingestion.github_client import GitHubClient, GitHubRateLimitError
from app.ingestion.github_ingestion import GitHubIngestionService
from app.models.engineering import (
    Commit,
    ContributorIdentityMatch,
    GraphBuildJob,
    Issue,
    NextStepDecision,
    Project,
    ProjectTimelineCache,
    PullRequest,
)
from app.models.workspace import Integration
from app.graph.insights import (
    build_commit_timeline,
    build_overview_summary,
    pluralize,
    resolve_contributor_identities,
)
from app.graph.health import build_github_health
from app.graph.explorer import build_project_graph_explorer
from app.graph.next_steps import build_next_steps
from app.graph.people import build_project_people
from app.graph.timeline import (
    build_project_timeline,
    compute_timeline_fingerprint,
    maybe_refine_theme_labels_with_ai,
)
from app.graph.service import GraphConstructionService
from app.graph.verification import verify_project_from_db
from app.api.deps import get_workspace_member

router = APIRouter(prefix="/workspaces/{workspace_slug}/graph", tags=["graph"])
logger = logging.getLogger(__name__)


async def _run_graph_build_job(
    job_id: str,
    project_id: str,
    rebuild: bool = False,
) -> None:
    async with AsyncSessionLocal() as status_db:
        job_result = await status_db.execute(
            select(GraphBuildJob).where(GraphBuildJob.id == job_id)
        )
        job = job_result.scalar_one_or_none()
        if not job:
            logger.error("Graph build job %s disappeared before processing", job_id)
            return
        job.status = "running"
        job.stage = "loading"
        job.progress = 1
        job.message = "Preparing to rebuild graph" if rebuild else "Loading project data"
        job.started_at = datetime.now(timezone.utc)
        await status_db.commit()

    async def report_progress(progress: int, stage: str, message: str) -> None:
        async with AsyncSessionLocal() as progress_db:
            result = await progress_db.execute(
                select(GraphBuildJob).where(GraphBuildJob.id == job_id)
            )
            current_job = result.scalar_one_or_none()
            if current_job and current_job.status == "running":
                current_job.progress = max(current_job.progress, min(progress, 99))
                current_job.stage = stage
                current_job.message = message
                await progress_db.commit()

    try:
        async with AsyncSessionLocal() as graph_db:
            service = GraphConstructionService(graph_db)
            if rebuild:
                await service.delete_project_graph(project_id)
                await report_progress(3, "deleting", "Existing graph removed")
            stats = await service.build_project_graph(
                project_id,
                progress_callback=report_progress,
            )
        async with AsyncSessionLocal() as finish_db:
            result = await finish_db.execute(
                select(GraphBuildJob).where(GraphBuildJob.id == job_id)
            )
            job = result.scalar_one_or_none()
            if job:
                job.status = "completed"
                job.progress = 100
                job.stage = "completed"
                job.message = "Graph build completed"
                job.stats = json.dumps(stats)
                job.finished_at = datetime.now(timezone.utc)
                await finish_db.commit()
        from app.agents.project_intelligence import invalidate_project_intelligence_cache

        invalidate_project_intelligence_cache(project_id)
    except Exception as exc:
        logger.exception("Graph build job %s failed", job_id)
        async with AsyncSessionLocal() as failure_db:
            result = await failure_db.execute(
                select(GraphBuildJob).where(GraphBuildJob.id == job_id)
            )
            job = result.scalar_one_or_none()
            if job:
                job.status = "failed"
                job.stage = "failed"
                job.message = "Graph build failed"
                job.error = str(exc)
                job.finished_at = datetime.now(timezone.utc)
                await failure_db.commit()


async def _queue_graph_build(
    db: AsyncSession,
    background_tasks: BackgroundTasks,
    project: Project,
    rebuild: bool = False,
) -> dict:
    project_id = str(project.id)
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:project_id, 2))"),
        {"project_id": project_id},
    )
    active_result = await db.execute(
        select(GraphBuildJob)
        .where(
            GraphBuildJob.project_id == project.id,
            GraphBuildJob.status.in_(("queued", "running")),
        )
        .order_by(GraphBuildJob.created_at.desc())
        .limit(1)
    )
    active_job = active_result.scalar_one_or_none()
    if active_job:
        raise HTTPException(status_code=409, detail="A graph build is already running for this project.")

    job = GraphBuildJob(
        project_id=project.id,
        message="Graph rebuild queued." if rebuild else "Graph build queued.",
    )
    db.add(job)
    await db.flush()
    await db.commit()
    background_tasks.add_task(_run_graph_build_job, str(job.id), project_id, rebuild)
    return {
        "job_id": str(job.id),
        "project_id": project_id,
        "status": job.status,
        "progress": job.progress,
        "stage": job.stage,
        "message": job.message,
    }


@router.post("/build/{project_id}", status_code=status.HTTP_202_ACCEPTED)
async def build_graph(
    workspace_slug: str,
    project_id: str,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    """
    Build knowledge graph for a project from its GitHub data.
    """
    workspace, _ = member_info
    
    # Verify project belongs to workspace
    result = await db.execute(
        select(Project).where(
            Project.id == project_id,
            Project.workspace_id == workspace.id,
        )
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    
    issue_count = await db.scalar(
        select(Issue.id).where(Issue.project_id == project.id).limit(1)
    )
    if not project.synced_at and not issue_count:
        raise HTTPException(
            status_code=400,
            detail="Project has no synced engineering data. Sync GitHub or Jira first.",
        )

    return await _queue_graph_build(db, background_tasks, project)


@router.get("/build/status/{job_id}")
async def graph_build_status(
    workspace_slug: str,
    job_id: str,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    workspace, _ = member_info
    result = await db.execute(
        select(GraphBuildJob)
        .join(Project, GraphBuildJob.project_id == Project.id)
        .where(
            GraphBuildJob.id == job_id,
            Project.workspace_id == workspace.id,
        )
    )
    job = result.scalar_one_or_none()
    if not job:
        raise HTTPException(status_code=404, detail="Graph build job not found.")
    return {
        "job_id": str(job.id),
        "project_id": str(job.project_id),
        "status": job.status,
        "progress": job.progress,
        "stage": job.stage,
        "message": job.message,
        "error": job.error,
        "stats": json.loads(job.stats) if job.stats else None,
        "created_at": job.created_at,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
    }


@router.get("/build/project/{project_id}/status")
async def latest_graph_build_status(
    workspace_slug: str,
    project_id: str,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    workspace, _ = member_info
    result = await db.execute(
        select(GraphBuildJob)
        .join(Project, GraphBuildJob.project_id == Project.id)
        .where(
            Project.id == project_id,
            Project.workspace_id == workspace.id,
        )
        .order_by(GraphBuildJob.created_at.desc())
        .limit(1)
    )
    job = result.scalar_one_or_none()
    if not job:
        return None
    return {
        "job_id": str(job.id),
        "project_id": str(job.project_id),
        "status": job.status,
        "progress": job.progress,
        "stage": job.stage,
        "message": job.message,
        "error": job.error,
        "stats": json.loads(job.stats) if job.stats else None,
        "created_at": job.created_at,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
    }


@router.post("/rebuild/{project_id}", status_code=status.HTTP_202_ACCEPTED)
async def rebuild_graph(
    workspace_slug: str,
    project_id: str,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    """
    Delete and rebuild knowledge graph for a project.
    """
    workspace, _ = member_info
    
    result = await db.execute(
        select(Project).where(
            Project.id == project_id,
            Project.workspace_id == workspace.id,
        )
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    
    return await _queue_graph_build(db, background_tasks, project, rebuild=True)


class IdentityResolutionRequest(BaseModel):
    source_key: str
    target_key: str
    action: str  # "confirm" | "dismiss" | "undo"


@router.get("/{project_id}/overview")
async def get_project_insights_overview(
    workspace_slug: str,
    project_id: str,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    """
    Return plain-English overview metrics calculated strictly from real repository data.
    Never ranks contributors by commit count.
    """
    workspace, _ = member_info
    result = await db.execute(
        select(Project).where(
            Project.id == project_id,
            Project.workspace_id == workspace.id,
        )
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    commits_res = await db.execute(
        select(Commit)
        .where(Commit.project_id == project.id)
        .order_by(Commit.committed_at.asc())
    )
    commits = commits_res.scalars().all()

    prs_res = await db.execute(
        select(PullRequest).where(PullRequest.project_id == project.id)
    )
    prs = prs_res.scalars().all()

    issues_res = await db.execute(
        select(Issue).where(Issue.project_id == project.id)
    )
    issues = issues_res.scalars().all()

    matches_res = await db.execute(
        select(ContributorIdentityMatch).where(
            ContributorIdentityMatch.project_id == project.id
        )
    )
    matches = matches_res.scalars().all()

    unique_commits_by_sha: dict[str, Commit] = {}
    for c in commits:
        if c.sha not in unique_commits_by_sha:
            unique_commits_by_sha[c.sha] = c
    unique_commits = list(unique_commits_by_sha.values())

    open_prs = sum(1 for pr in prs if pr.state == "open")
    merged_prs = sum(1 for pr in prs if pr.state == "merged")
    closed_prs = sum(1 for pr in prs if pr.state == "closed")

    now_utc = datetime.now(timezone.utc)
    timeline = build_commit_timeline(unique_commits, now=now_utc)
    identities = resolve_contributor_identities(
        unique_commits, prs, matches=matches, now=now_utc
    )

    activity_dates: list[datetime] = []
    for c in unique_commits:
        dt = c.committed_at
        activity_dates.append(dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc))
    for pr in prs:
        dt = pr.merged_at or pr.updated_at or pr.created_at
        activity_dates.append(dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc))
    for issue in issues:
        dt = issue.updated_at or issue.created_at
        if dt:
            activity_dates.append(dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc))

    last_activity_at = max(activity_dates) if activity_dates else None

    summary_info = build_overview_summary(
        project_name=project.name,
        commits=unique_commits,
        prs=prs,
        issues=issues,
        active_30d_count=len(identities["active_contributors_30d"]),
        all_time_contributors_count=identities["all_time_count"],
        last_activity_at=last_activity_at,
        now=now_utc,
    )

    total_commits = len(unique_commits)
    total_issues = len(issues)

    data_notes: list[str] = []
    if not project.synced_at and total_commits == 0:
        data_notes.append("Not enough data yet: repository has not been synced.")
    elif timeline["granularity"] == "month":
        data_notes.append(
            f"Showing monthly bars across {pluralize(timeline['total_weeks'], 'week')} of history."
        )
    elif len(timeline["buckets"]) < 2 and total_commits > 0:
        data_notes.append(
            "Only 1 week of commit history is currently recorded; multi-week trends need more history."
        )
    if len(prs) == 0 and total_commits > 0:
        data_notes.append("No pull requests found in the synced repository history.")
    if identities["merged_count"] > 0:
        data_notes.append(
            f"Automatically merged {pluralize(identities['merged_count'], 'contributor identity')} via GitHub logins or confirmed links."
        )

    return {
        "project_id": str(project.id),
        "project_name": project.name,
        "github_repo": project.github_repo_full_name,
        "jira_project_key": project.jira_project_key,
        "synced_at": project.synced_at.isoformat() if project.synced_at else None,
        "summary": summary_info["summary"],
        "recent_commits_30d": summary_info["recent_commits_30d"],
        "previous_commits_30d": summary_info["previous_commits_30d"],
        "days_since_last_activity": summary_info["days_since_last_activity"],
        "total_commits": total_commits,
        "commit_granularity": timeline["granularity"],
        "commits_per_period": timeline["buckets"],
        "open_prs": open_prs,
        "merged_prs": merged_prs,
        "closed_prs": closed_prs,
        "active_contributors_30d": identities["active_contributors_30d"],
        "all_contributors": identities["all_contributors"],
        "all_time_contributors_count": identities["all_time_count"],
        "uncertain_identity_matches": identities["uncertain_matches"],
        "last_activity_at": last_activity_at.isoformat() if last_activity_at else None,
        "total_issues": total_issues,
        "data_notes": data_notes,
    }


@router.post("/{project_id}/identities/resolve")
async def resolve_project_identity_match(
    workspace_slug: str,
    project_id: str,
    body: IdentityResolutionRequest,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    """Confirm, dismiss, or undo a suggested duplicate contributor match for this project."""
    workspace, _ = member_info
    if body.action not in ("confirm", "dismiss", "undo"):
        raise HTTPException(
            status_code=400, detail="Action must be 'confirm', 'dismiss', or 'undo'"
        )

    result = await db.execute(
        select(Project).where(
            Project.id == project_id,
            Project.workspace_id == workspace.id,
        )
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    key_a, key_b = (
        (body.source_key, body.target_key)
        if body.source_key <= body.target_key
        else (body.target_key, body.source_key)
    )

    if body.action == "undo":
        await db.execute(
            delete(ContributorIdentityMatch).where(
                ContributorIdentityMatch.project_id == project.id,
                ContributorIdentityMatch.source_key == key_a,
                ContributorIdentityMatch.target_key == key_b,
            )
        )
        await db.flush()
        from app.agents.project_intelligence import invalidate_project_intelligence_cache

        invalidate_project_intelligence_cache(project.id)
        return {"status": "undone", "source_key": key_a, "target_key": key_b}

    status_value = "confirmed" if body.action == "confirm" else "dismissed"

    existing_res = await db.execute(
        select(ContributorIdentityMatch).where(
            ContributorIdentityMatch.project_id == project.id,
            ContributorIdentityMatch.source_key == key_a,
            ContributorIdentityMatch.target_key == key_b,
        )
    )
    existing = existing_res.scalar_one_or_none()
    if existing:
        existing.status = status_value
    else:
        db.add(
            ContributorIdentityMatch(
                project_id=project.id,
                source_key=key_a,
                target_key=key_b,
                status=status_value,
            )
        )
    await db.flush()
    from app.agents.project_intelligence import invalidate_project_intelligence_cache

    invalidate_project_intelligence_cache(project.id)
    return {"status": status_value, "source_key": key_a, "target_key": key_b}


def _has_configured_llm() -> bool:
    settings = get_settings()
    if settings.LLM_PROVIDER == "openai":
        return bool(settings.OPENAI_API_KEY)
    if settings.LLM_PROVIDER == "anthropic":
        return bool(settings.ANTHROPIC_API_KEY)
    if settings.LLM_PROVIDER == "ollama":
        return bool(settings.OLLAMA_BASE_URL)
    return False


@router.get("/{project_id}/timeline")
async def get_project_timeline(
    workspace_slug: str,
    project_id: str,
    use_ai: bool = Query(default=True),
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    """
    Return View 2 (Timeline): periods newest first (weekly for busy months, monthly otherwise),
    theme cards grouped from linked PRs/issues, clean changed files, and non-vague messages,
    plus explicit inactive gaps.
    """
    workspace, _ = member_info
    result = await db.execute(
        select(Project).where(
            Project.id == project_id,
            Project.workspace_id == workspace.id,
        )
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    commits = (
        await db.execute(
            select(Commit)
            .where(Commit.project_id == project.id)
            .order_by(Commit.committed_at.desc())
        )
    ).scalars().all()
    prs = (
        await db.execute(select(PullRequest).where(PullRequest.project_id == project.id))
    ).scalars().all()
    issues = (
        await db.execute(select(Issue).where(Issue.project_id == project.id))
    ).scalars().all()
    matches = (
        await db.execute(
            select(ContributorIdentityMatch).where(
                ContributorIdentityMatch.project_id == project.id
            )
        )
    ).scalars().all()

    dedup_by_sha: dict[str, Commit] = {}
    for c in commits:
        existing = dedup_by_sha.get(c.sha)
        if existing is None:
            dedup_by_sha[c.sha] = c
        elif (c.changed_files and not existing.changed_files) or (
            c.author_login and not existing.author_login
        ):
            dedup_by_sha[c.sha] = c
    unique_commits = list(dedup_by_sha.values())

    fingerprint = compute_timeline_fingerprint(unique_commits, prs, issues)
    cached_row = (
        await db.execute(
            select(ProjectTimelineCache).where(
                ProjectTimelineCache.project_id == project.id,
                ProjectTimelineCache.fingerprint == fingerprint,
            )
        )
    ).scalar_one_or_none()

    cached_labels: dict[str, dict[str, str]] | None = None
    ai_model: str | None = None
    if cached_row and use_ai:
        try:
            cached_labels = json.loads(cached_row.theme_labels_json)
            ai_model = cached_row.model_used
        except Exception:
            cached_labels = None

    now_utc = datetime.now(timezone.utc)
    timeline = build_project_timeline(
        project_id=str(project.id),
        project_name=project.name,
        github_repo=project.github_repo_full_name,
        commits=unique_commits,
        prs=prs,
        issues=issues,
        identity_matches=matches,
        cached_theme_labels=cached_labels,
        ai_model_used=ai_model,
        now=now_utc,
    )

    if use_ai and cached_labels is None and unique_commits and _has_configured_llm():
        clusters: dict[str, list[dict]] = {}
        prs_by_theme: dict[str, dict[int, dict]] = {}
        issues_by_theme: dict[str, dict[str, dict]] = {}
        for item in timeline["items"]:
            if item.get("kind") != "period":
                continue
            for card in item.get("themes", []):
                tid = card["theme_id"]
                if tid == "other":
                    continue
                cluster_list = clusters.setdefault(tid, [])
                for c in card["commits"]:
                    cluster_list.append(
                        {
                            "first_line": c["first_line"],
                            "clean_files": c["changed_files"],
                            "theme_label": card["label"],
                        }
                    )
                for p in card["related_prs"]:
                    prs_by_theme.setdefault(tid, {})[p["number"]] = p
                for iss in card["related_issues"]:
                    issues_by_theme.setdefault(tid, {})[iss["issue_key"]] = iss

        if clusters:
            refined, model_used = await maybe_refine_theme_labels_with_ai(
                clusters=clusters,
                prs_by_theme={k: list(v.values()) for k, v in prs_by_theme.items()},
                issues_by_theme={k: list(v.values()) for k, v in issues_by_theme.items()},
                llm_provider=get_llm_provider(),
            )
            if refined:
                if cached_row:
                    cached_row.theme_labels_json = json.dumps(refined)
                    cached_row.model_used = model_used
                else:
                    db.add(
                        ProjectTimelineCache(
                            project_id=project.id,
                            fingerprint=fingerprint,
                            model_used=model_used,
                            theme_labels_json=json.dumps(refined),
                        )
                    )
                await db.flush()
                timeline = build_project_timeline(
                    project_id=str(project.id),
                    project_name=project.name,
                    github_repo=project.github_repo_full_name,
                    commits=unique_commits,
                    prs=prs,
                    issues=issues,
                    identity_matches=matches,
                    cached_theme_labels=refined,
                    ai_model_used=model_used,
                    now=now_utc,
                )

    return timeline


@router.post("/{project_id}/timeline/backfill-files")
async def backfill_project_timeline_files(
    workspace_slug: str,
    project_id: str,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    """
    Fetch missing changed_files for older commits and PR commit links,
    respecting GitHub rate limits.
    """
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
        raise HTTPException(status_code=404, detail="Project not found")
    if not project.github_repo_full_name:
        raise HTTPException(status_code=400, detail="Project has no GitHub repository linked")

    integration = (
        await db.execute(
            select(Integration).where(
                Integration.workspace_id == workspace.id,
                Integration.provider == "github",
                Integration.is_active == True,
            )
        )
    ).scalar_one_or_none()
    if not integration or not integration.access_token:
        raise HTTPException(status_code=400, detail="GitHub integration is not connected")

    service = GitHubIngestionService(db)
    try:
        result = await service.backfill_missing_commit_files(project, integration.access_token)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if result["commits_updated"] > 0 or result["prs_updated"] > 0:
        await db.execute(
            delete(ProjectTimelineCache).where(
                ProjectTimelineCache.project_id == project.id
            )
        )
        await db.flush()
        from app.agents.project_intelligence import invalidate_project_intelligence_cache

        invalidate_project_intelligence_cache(project.id)

    return result


@router.get("/{project_id}/people")
async def get_project_people(
    workspace_slug: str,
    project_id: str,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    """
    Return View 3 (People): resolved contributors sorted by most recently active,
    separated into last 30 days vs earlier contributors, their Timeline themes,
    PRs, issues, expandable recent commits, and a 'Who knows what' theme map.
    Never returns rankings, scores, leaderboards, or commit-count comparisons.
    """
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
        raise HTTPException(status_code=404, detail="Project not found")

    commits = (
        await db.execute(
            select(Commit)
            .where(Commit.project_id == project.id)
            .order_by(Commit.committed_at.desc())
        )
    ).scalars().all()
    prs = (
        await db.execute(select(PullRequest).where(PullRequest.project_id == project.id))
    ).scalars().all()
    issues = (
        await db.execute(select(Issue).where(Issue.project_id == project.id))
    ).scalars().all()
    matches = (
        await db.execute(
            select(ContributorIdentityMatch).where(
                ContributorIdentityMatch.project_id == project.id
            )
        )
    ).scalars().all()

    dedup_by_sha: dict[str, Commit] = {}
    for c in commits:
        existing = dedup_by_sha.get(c.sha)
        if existing is None:
            dedup_by_sha[c.sha] = c
        elif (c.changed_files and not existing.changed_files) or (
            c.author_login and not existing.author_login
        ):
            dedup_by_sha[c.sha] = c
    unique_commits = list(dedup_by_sha.values())

    fingerprint = compute_timeline_fingerprint(unique_commits, prs, issues)
    cached_row = (
        await db.execute(
            select(ProjectTimelineCache).where(
                ProjectTimelineCache.project_id == project.id,
                ProjectTimelineCache.fingerprint == fingerprint,
            )
        )
    ).scalar_one_or_none()

    cached_labels: dict[str, dict[str, str]] | None = None
    if cached_row:
        try:
            cached_labels = json.loads(cached_row.theme_labels_json)
        except Exception:
            cached_labels = None

    return build_project_people(
        project_id=str(project.id),
        project_name=project.name,
        github_repo=project.github_repo_full_name,
        commits=unique_commits,
        prs=prs,
        issues=issues,
        identity_matches=matches,
        cached_theme_labels=cached_labels,
        now=datetime.now(timezone.utc),
    )


_LIVE_GITHUB_HEALTH_CACHE: dict[str, tuple[float, dict]] = {}
_LIVE_GITHUB_HEALTH_TTL_SECONDS = 300.0


async def _collect_live_github_health_data(
    db: AsyncSession,
    project: Project,
    workspace_id,
    commits: list[Commit],
    prs: list[PullRequest],
    *,
    force_refresh: bool = False,
) -> dict:
    """Shared live GitHub probe used by both View 4 (Health) and View 5 (Next Steps)."""
    live_github: dict = {"missing_notes": []}
    integration = (
        await db.execute(
            select(Integration).where(
                Integration.workspace_id == workspace_id,
                Integration.provider == "github",
                Integration.is_active == True,
            )
        )
    ).scalar_one_or_none()

    if not project.github_repo_full_name:
        live_github["missing_notes"].append("No GitHub repository is linked to this project.")
        return live_github
    if not integration or not integration.access_token:
        live_github["branches_reason"] = "GitHub is not connected for this workspace."
        live_github["missing_notes"].append(
            "Connect a GitHub token to inspect live branches and protection rules."
        )
        return live_github

    cache_key = (
        f"{project.id}:"
        f"{project.synced_at.isoformat() if project.synced_at else 'nosync'}:"
        f"{integration.synced_at.isoformat() if getattr(integration, 'synced_at', None) else 'noint'}"
    )
    now_mono = time.monotonic()
    if not force_refresh:
        cached = _LIVE_GITHUB_HEALTH_CACHE.get(cache_key)
        if cached is not None and (now_mono - cached[0]) < _LIVE_GITHUB_HEALTH_TTL_SECONDS:
            return cached[1]

    repo_name = project.github_repo_full_name
    client = GitHubClient(integration.access_token)
    sem = asyncio.Semaphore(6)
    try:
        repo_meta = await client.get_repo(repo_name)
        default_branch = repo_meta.get("default_branch") or project.default_branch
        live_github["default_branch"] = default_branch
        if default_branch and project.default_branch != default_branch:
            project.default_branch = default_branch

        if default_branch:
            (
                default_raw_commits,
                raw_prs,
                raw_branches,
                classic_prot,
                branch_rules,
            ) = await asyncio.gather(
                client.get_commits(repo_name, branch=default_branch),
                client.get_pull_requests(repo_name, state="all"),
                client.get_branches(repo_name),
                client.get_branch_protection_status(repo_name, default_branch),
                client.get_branch_rules_status(repo_name, default_branch),
            )

            default_shas = {c["sha"] for c in default_raw_commits if c.get("sha")}
            live_github["default_branch_shas"] = default_shas
            for c in commits:
                if c.sha in default_shas and getattr(c, "on_default_branch", None) is None:
                    c.on_default_branch = True
                    c.branch = default_branch

            raw_pr_map = {rp["number"]: rp for rp in raw_prs}

            async def _fetch_pr_probe(pr: PullRequest):
                rp = raw_pr_map.get(pr.number, {})
                merge_sha = rp.get("merge_commit_sha") or getattr(pr, "merge_commit_sha", None)
                pr_shas: list[str] = []
                if pr.commit_shas:
                    try:
                        pr_shas = json.loads(pr.commit_shas)
                    except Exception:
                        pr_shas = []

                commit_sigs: list[tuple[str, str]] = []
                rev_count = pr.review_count
                remaining = client.rate_limit_remaining
                if remaining is None or remaining > 25:
                    async def _get_commits_for_pr():
                        try:
                            return await client.get_pr_commits(repo_name, pr.number)
                        except (GitHubRateLimitError, Exception):
                            return None

                    async def _get_reviews_for_pr():
                        if pr.state != "merged":
                            return None
                        try:
                            return await client.get_pr_reviews(repo_name, pr.number)
                        except (GitHubRateLimitError, Exception):
                            return None

                    async with sem:
                        raw_pr_commits, reviews = await asyncio.gather(
                            _get_commits_for_pr(),
                            _get_reviews_for_pr(),
                        )
                    if raw_pr_commits is not None:
                        pr_shas = [rc["sha"] for rc in raw_pr_commits if rc.get("sha")]
                        for rc in raw_pr_commits:
                            c_info = rc.get("commit", {})
                            msg_first = (
                                (c_info.get("message") or "").splitlines()[0].strip().lower()
                            )
                            a_email = (
                                ((c_info.get("author") or {}).get("email") or "").strip().lower()
                            )
                            commit_sigs.append((msg_first, a_email))
                    if reviews is not None:
                        rev_count = len(reviews)

                return pr.number, merge_sha, pr_shas, commit_sigs, rev_count

            async def _fetch_branch_probe(b: dict):
                b_name = b.get("name", "")
                entry: dict = {
                    "name": b_name,
                    "protected": bool(b.get("protected", False)),
                    "url": f"https://github.com/{repo_name}/tree/{b_name}",
                    "ahead_by": None,
                    "last_commit_at": None,
                }
                if b_name != default_branch:
                    remaining = client.rate_limit_remaining
                    if remaining is None or remaining > 25:
                        try:
                            async with sem:
                                b_detail, cmp_res = await asyncio.gather(
                                    client.get_branch(repo_name, b_name),
                                    client.compare_branches(repo_name, default_branch, b_name),
                                )
                            commit_obj = (b_detail.get("commit") or {}).get("commit") or {}
                            entry["last_commit_at"] = (
                                (commit_obj.get("committer") or {}).get("date")
                                or (commit_obj.get("author") or {}).get("date")
                            )
                            entry["ahead_by"] = cmp_res.get("ahead_by")
                        except (GitHubRateLimitError, Exception):
                            pass
                return entry

            pr_results, branches_out = await asyncio.gather(
                asyncio.gather(*(_fetch_pr_probe(pr) for pr in prs)),
                asyncio.gather(*(_fetch_branch_probe(b) for b in raw_branches)),
            )

            pr_details: dict[int, dict] = {}
            prs_by_num = {pr.number: pr for pr in prs}
            for pr_num, merge_sha, pr_shas, commit_sigs, rev_count in pr_results:
                pr_obj = prs_by_num.get(pr_num)
                if pr_obj is not None:
                    if merge_sha and getattr(pr_obj, "merge_commit_sha", None) != merge_sha:
                        pr_obj.merge_commit_sha = merge_sha
                    if not pr_obj.commit_shas and pr_shas:
                        pr_obj.commit_shas = json.dumps(pr_shas)
                    if pr_obj.state == "merged" and pr_obj.review_count != rev_count:
                        pr_obj.review_count = rev_count
                pr_details[pr_num] = {
                    "merge_commit_sha": merge_sha,
                    "commit_shas": pr_shas,
                    "commit_signatures": commit_sigs,
                    "review_count": rev_count,
                }

            live_github["pr_details"] = pr_details
            live_github["branches"] = list(branches_out)
            live_github["classic_protection"] = classic_prot
            live_github["branch_rules"] = branch_rules

        await db.flush()
        _LIVE_GITHUB_HEALTH_CACHE[cache_key] = (time.monotonic(), live_github)
    except ValueError as exc:
        msg = str(exc)
        if "Invalid GitHub token" in msg:
            live_github["branches_reason"] = "Connected GitHub token is invalid or expired (HTTP 401)."
            live_github["missing_notes"].append(
                "Reconnect your GitHub token in Workspace Settings (401 Unauthorized)."
            )
        else:
            live_github["branches_reason"] = msg
            live_github["missing_notes"].append(msg)
    except Exception as exc:
        logger.warning("Failed live GitHub health checks for %s: %s", repo_name, exc)
        live_github["branches_reason"] = "Could not complete live GitHub health check."
        live_github["missing_notes"].append(
            "Live GitHub inspection encountered an error; some checks are Unknown."
        )
    finally:
        await client.close()

    return live_github


@router.get("/{project_id}/health")
async def get_project_github_health(
    workspace_slug: str,
    project_id: str,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    """
    Return View 4 (GitHub Health): 5 hygiene checks ordered Needs attention -> Unknown -> Good.
    Missing data or GitHub permissions always returns 'unknown', never 'good' or 'needs_attention'.
    """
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
        raise HTTPException(status_code=404, detail="Project not found")

    commits = (
        await db.execute(
            select(Commit)
            .where(Commit.project_id == project.id)
            .order_by(Commit.committed_at.desc())
        )
    ).scalars().all()
    prs = (
        await db.execute(select(PullRequest).where(PullRequest.project_id == project.id))
    ).scalars().all()

    dedup_by_sha: dict[str, Commit] = {}
    for c in commits:
        existing = dedup_by_sha.get(c.sha)
        if existing is None:
            dedup_by_sha[c.sha] = c
        elif (c.changed_files and not existing.changed_files) or (
            getattr(c, "on_default_branch", None) is not None
            and getattr(existing, "on_default_branch", None) is None
        ):
            dedup_by_sha[c.sha] = c
    unique_commits = list(dedup_by_sha.values())

    live_github = await _collect_live_github_health_data(
        db, project, workspace.id, commits, prs
    )

    return build_github_health(
        project_id=str(project.id),
        project_name=project.name,
        github_repo=project.github_repo_full_name,
        default_branch=project.default_branch,
        commits=unique_commits,
        prs=prs,
        live_github=live_github,
        now=datetime.now(timezone.utc),
    )


class NextStepResolutionRequest(BaseModel):
    suggestion_id: str
    action: str  # "done" | "dismiss" | "undo"


@router.get("/{project_id}/next-steps")
async def get_project_next_steps(
    workspace_slug: str,
    project_id: str,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    """
    Return View 5 (Next Steps): up to 5 prioritized, evidence-backed suggestions derived strictly
    from GitHub Health, People, Timeline, PRs, and Issues, with saved Done/Dismiss/Undo states.
    """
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
        raise HTTPException(status_code=404, detail="Project not found")

    commits = (
        await db.execute(
            select(Commit)
            .where(Commit.project_id == project.id)
            .order_by(Commit.committed_at.desc())
        )
    ).scalars().all()
    prs = (
        await db.execute(select(PullRequest).where(PullRequest.project_id == project.id))
    ).scalars().all()
    issues = (
        await db.execute(select(Issue).where(Issue.project_id == project.id))
    ).scalars().all()
    matches = (
        await db.execute(
            select(ContributorIdentityMatch).where(
                ContributorIdentityMatch.project_id == project.id
            )
        )
    ).scalars().all()
    decisions = (
        await db.execute(
            select(NextStepDecision).where(NextStepDecision.project_id == project.id)
        )
    ).scalars().all()

    dedup_by_sha: dict[str, Commit] = {}
    for c in commits:
        existing = dedup_by_sha.get(c.sha)
        if existing is None:
            dedup_by_sha[c.sha] = c
        elif (c.changed_files and not existing.changed_files) or (
            getattr(c, "on_default_branch", None) is not None
            and getattr(existing, "on_default_branch", None) is None
        ) or (c.author_login and not existing.author_login):
            dedup_by_sha[c.sha] = c
    unique_commits = list(dedup_by_sha.values())

    now_utc = datetime.now(timezone.utc)
    live_github = await _collect_live_github_health_data(
        db, project, workspace.id, commits, prs
    )
    health = build_github_health(
        project_id=str(project.id),
        project_name=project.name,
        github_repo=project.github_repo_full_name,
        default_branch=project.default_branch,
        commits=unique_commits,
        prs=prs,
        live_github=live_github,
        now=now_utc,
    )

    fingerprint = compute_timeline_fingerprint(unique_commits, prs, issues)
    cached_row = (
        await db.execute(
            select(ProjectTimelineCache).where(
                ProjectTimelineCache.project_id == project.id,
                ProjectTimelineCache.fingerprint == fingerprint,
            )
        )
    ).scalar_one_or_none()
    cached_labels: dict[str, dict[str, str]] | None = None
    if cached_row:
        try:
            cached_labels = json.loads(cached_row.theme_labels_json)
        except Exception:
            cached_labels = None

    timeline = build_project_timeline(
        project_id=str(project.id),
        project_name=project.name,
        github_repo=project.github_repo_full_name,
        commits=unique_commits,
        prs=prs,
        issues=issues,
        identity_matches=matches,
        cached_theme_labels=cached_labels,
        now=now_utc,
    )
    people = build_project_people(
        project_id=str(project.id),
        project_name=project.name,
        github_repo=project.github_repo_full_name,
        commits=unique_commits,
        prs=prs,
        issues=issues,
        identity_matches=matches,
        cached_theme_labels=cached_labels,
        now=now_utc,
    )

    return build_next_steps(
        project_id=str(project.id),
        project_name=project.name,
        github_repo=project.github_repo_full_name,
        project_synced_at=project.synced_at,
        health=health,
        people=people,
        timeline=timeline,
        prs=prs,
        issues=issues,
        decisions=decisions,
        now=now_utc,
    )


@router.post("/{project_id}/next-steps/resolve")
async def resolve_project_next_step(
    workspace_slug: str,
    project_id: str,
    body: NextStepResolutionRequest,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    """Save Done, Dismiss, or Undo state for a Next Steps suggestion."""
    workspace, _ = member_info
    if body.action not in ("done", "dismiss", "undo"):
        raise HTTPException(
            status_code=400, detail="Action must be 'done', 'dismiss', or 'undo'"
        )

    project = (
        await db.execute(
            select(Project).where(
                Project.id == project_id,
                Project.workspace_id == workspace.id,
            )
        )
    ).scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    if body.action == "undo":
        await db.execute(
            delete(NextStepDecision).where(
                NextStepDecision.project_id == project.id,
                NextStepDecision.suggestion_id == body.suggestion_id,
            )
        )
        await db.flush()
        from app.agents.project_intelligence import invalidate_project_intelligence_cache

        invalidate_project_intelligence_cache(project.id)
        return {"status": "undone", "suggestion_id": body.suggestion_id}

    status_value = "done" if body.action == "done" else "dismissed"
    existing = (
        await db.execute(
            select(NextStepDecision).where(
                NextStepDecision.project_id == project.id,
                NextStepDecision.suggestion_id == body.suggestion_id,
            )
        )
    ).scalar_one_or_none()
    now_utc = datetime.now(timezone.utc)
    if existing:
        existing.status = status_value
        existing.synced_at_snapshot = project.synced_at
        existing.updated_at = now_utc
    else:
        db.add(
            NextStepDecision(
                project_id=project.id,
                suggestion_id=body.suggestion_id,
                status=status_value,
                synced_at_snapshot=project.synced_at,
                updated_at=now_utc,
            )
        )
    await db.flush()
    from app.agents.project_intelligence import invalidate_project_intelligence_cache

    invalidate_project_intelligence_cache(project.id)
    return {
        "status": status_value,
        "suggestion_id": body.suggestion_id,
        "needs_recheck": False,
    }


@router.get("/{project_id}/explorer")
async def get_project_explorer(
    workspace_slug: str,
    project_id: str,
    focus_id: str | None = Query(default=None),
    q: str | None = Query(default=None),
    full: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    """
    Return View 6 (Graph Explorer) payload: merged contributor nodes, Timeline themes,
    PRs, commits, issues, and changed files with strictly verified real relationships.
    """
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
        raise HTTPException(status_code=404, detail="Project not found")

    commits = (
        await db.execute(
            select(Commit)
            .where(Commit.project_id == project.id)
            .order_by(Commit.committed_at.desc())
        )
    ).scalars().all()
    prs = (
        await db.execute(select(PullRequest).where(PullRequest.project_id == project.id))
    ).scalars().all()
    issues = (
        await db.execute(select(Issue).where(Issue.project_id == project.id))
    ).scalars().all()
    matches = (
        await db.execute(
            select(ContributorIdentityMatch).where(
                ContributorIdentityMatch.project_id == project.id
            )
        )
    ).scalars().all()

    dedup_by_sha: dict[str, Commit] = {}
    for c in commits:
        existing = dedup_by_sha.get(c.sha)
        if existing is None:
            dedup_by_sha[c.sha] = c
        elif (c.changed_files and not existing.changed_files) or (
            c.author_login and not existing.author_login
        ):
            dedup_by_sha[c.sha] = c
    unique_commits = list(dedup_by_sha.values())

    fingerprint = compute_timeline_fingerprint(unique_commits, prs, issues)
    cached_row = (
        await db.execute(
            select(ProjectTimelineCache).where(
                ProjectTimelineCache.project_id == project.id,
                ProjectTimelineCache.fingerprint == fingerprint,
            )
        )
    ).scalar_one_or_none()
    cached_labels: dict[str, dict[str, str]] | None = None
    if cached_row:
        try:
            cached_labels = json.loads(cached_row.theme_labels_json)
        except Exception:
            cached_labels = None

    # Fetch real PR reviewers only on initial load for PRs with recorded reviews
    pr_reviewers: dict[int, list[dict[str, str]]] = {}
    reviewed_prs = [pr for pr in prs if int(getattr(pr, "review_count", 0) or 0) > 0]
    if reviewed_prs and project.github_repo_full_name and not focus_id and not q:
        integration = (
            await db.execute(
                select(Integration).where(
                    Integration.workspace_id == workspace.id,
                    Integration.provider == "github",
                    Integration.is_active == True,
                )
            )
        ).scalar_one_or_none()
        if integration and integration.access_token:
            client = GitHubClient(integration.access_token)
            try:
                for pr in reviewed_prs[:20]:
                    remaining = client.rate_limit_remaining
                    if remaining is not None and remaining <= 25:
                        break
                    try:
                        raw_reviews = await client.get_pr_reviews(
                            project.github_repo_full_name, pr.number
                        )
                        reviewers_seen: set[str] = set()
                        items: list[dict[str, str]] = []
                        for rv in raw_reviews:
                            login = ((rv.get("user") or {}).get("login") or "").strip()
                            if not login or login.lower() in reviewers_seen:
                                continue
                            if login.lower() == (pr.author or "").strip().lower():
                                continue
                            reviewers_seen.add(login.lower())
                            items.append({"login": login, "state": rv.get("state") or "REVIEWED"})
                        if items:
                            pr_reviewers[pr.number] = items
                    except GitHubRateLimitError:
                        break
                    except Exception:
                        continue
            finally:
                await client.close()

    return build_project_graph_explorer(
        project_id=str(project.id),
        project_name=project.name,
        github_repo=project.github_repo_full_name,
        default_branch=project.default_branch,
        commits=unique_commits,
        prs=prs,
        issues=issues,
        identity_matches=matches,
        cached_theme_labels=cached_labels,
        pr_reviewers=pr_reviewers or None,
        now=datetime.now(timezone.utc),
        compact_if_large=not full,
        focus_id=focus_id,
        search_query=q,
    )


@router.get("/{project_id}/verify")
async def verify_project_accuracy_endpoint(
    workspace_slug: str,
    project_id: str,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    """Audit Postgres/Neo4j/Explorer parity and run ground-truth oracle accuracy checks for Copilot."""
    workspace, _ = member_info
    result = await db.execute(
        select(Project).where(
            Project.id == project_id,
            Project.workspace_id == workspace.id,
        )
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return await verify_project_from_db(db, project)


@router.get("/{project_id}")
async def get_graph(
    workspace_slug: str,
    project_id: str,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    """Return the persisted graph for a project in the current workspace."""
    workspace, _ = member_info
    result = await db.execute(
        select(Project).where(
            Project.id == project_id,
            Project.workspace_id == workspace.id,
        )
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    service = GraphConstructionService(db)
    try:
        graph = await service.get_project_graph(project_id)
    except Exception:
        logger.exception("Graph retrieval failed for project %s", project_id)
        raise HTTPException(status_code=500, detail="Graph retrieval failed")

    return {"project_id": project_id, **graph}


@router.delete("/{project_id}")
async def delete_graph(
    workspace_slug: str,
    project_id: str,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    """
    Delete all graph data for a project.
    """
    workspace, _ = member_info
    
    result = await db.execute(
        select(Project).where(
            Project.id == project_id,
            Project.workspace_id == workspace.id,
        )
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:project_id, 2))"),
        {"project_id": str(project.id)},
    )
    active_result = await db.execute(
        select(GraphBuildJob)
        .where(
            GraphBuildJob.project_id == project.id,
            GraphBuildJob.status.in_(("queued", "running")),
        )
        .limit(1)
    )
    if active_result.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="Cannot delete the graph while a build is running.")

    service = GraphConstructionService(db)
    try:
        await service.delete_project_graph(project_id)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Graph deletion failed: {str(e)}")
    
    return {
        "project_id": project_id,
        "status": "deleted",
    }
