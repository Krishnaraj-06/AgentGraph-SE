import json
from datetime import UTC, datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import text

from app.api.deps import get_workspace_member
from app.core.config import get_settings
from app.db.postgres import AsyncSessionLocal, get_db
from app.graph.service import GraphConstructionService
from app.ingestion.github_client import GitHubClient
from app.ingestion.github_ingestion import GitHubIngestionService
from app.ingestion.jira_client import JiraClient
from app.ingestion.jira_ingestion import JiraIngestionService
from app.models.engineering import Commit, Issue, Project, ProjectSyncJob, PullRequest
from app.models.workspace import Integration
from app.schemas.github import (
    GitHubConnectRequest,
    GitHubConnectResponse,
    GitHubLinkRepoRequest,
    GitHubRepoItem,
    PublicPresetRepo,
    SyncJobResponse,
    SyncStatusResponse,
    SyncTriggerResponse,
)
from app.schemas.jira import is_public_jira_site

router = APIRouter(prefix="/workspaces/{workspace_slug}/github", tags=["github"])

PUBLIC_BENCHMARK_REPOS: list[dict[str, str]] = [
    {
        "name": "Apache ZooKeeper",
        "full_name": "apache/zookeeper",
        "stack": "Java · Distributed Consensus · GitHub + Live Jira",
        "description": (
            "Real GitHub commits & PRs linked to live Apache Jira (ZOOKEEPER) "
            "tickets and release versions — no Jira account required."
        ),
        "jira_site_url": "https://issues.apache.org/jira",
        "jira_project_key": "ZOOKEEPER",
    },
    {
        "name": "Apache Ozone",
        "full_name": "apache/ozone",
        "stack": "Java · Distributed Storage · GitHub + Live Jira",
        "description": (
            "Multi-module object store where commits trace cleanly to live "
            "Apache Jira (HDDS) issues and releases."
        ),
        "jira_site_url": "https://issues.apache.org/jira",
        "jira_project_key": "HDDS",
    },
    {
        "name": "Full Stack FastAPI Template",
        "full_name": "fastapi/full-stack-fastapi-template",
        "stack": "FastAPI · React · TypeScript · Docker",
        "description": (
            "Complex full-stack multi-module repo ideal for testing "
            "multi-service knowledge graphs and PR coupling."
        ),
    },
    {
        "name": "Flask",
        "full_name": "pallets/flask",
        "stack": "Python · Pytest · Sphinx Docs",
        "description": (
            "Mature open-source Python framework with dense contributor "
            "collaboration, PR reviews, and issue traceability."
        ),
    },
    {
        "name": "SWR",
        "full_name": "vercel/swr",
        "stack": "TypeScript · React Hooks · Tests",
        "description": (
            "Modular TypeScript library with clean PR history, core hooks, "
            "cache adapters, and test coverage."
        ),
    },
    {
        "name": "Express",
        "full_name": "expressjs/express",
        "stack": "Node.js · JavaScript · Middleware",
        "description": (
            "Classic multi-maintainer Node.js framework great for subsystem "
            "ownership and long-range commit timelines."
        ),
    },
]


def resolve_public_jira_site_for_project(project: Project) -> str | None:
    """Resolve an allowlisted public read-only Jira host for known public GitHub+Jira projects."""
    repo_lower = (project.github_repo_full_name or "").strip().lower()
    key_upper = (project.jira_project_key or "").strip().upper()
    for preset in PUBLIC_BENCHMARK_REPOS:
        site_url = preset.get("jira_site_url")
        if not site_url:
            continue
        if preset["full_name"].lower() == repo_lower or (
            key_upper and preset.get("jira_project_key", "").upper() == key_upper
        ):
            return site_url
    if repo_lower.startswith("apache/") and key_upper:
        return "https://issues.apache.org/jira"
    return None


@router.get("/public-presets", response_model=list[PublicPresetRepo])
async def list_public_presets(
    workspace_slug: str,
    member_info: tuple = Depends(get_workspace_member),
):
    """Return curated complex public GitHub repositories ready for instant testing."""
    return [PublicPresetRepo(**item) for item in PUBLIC_BENCHMARK_REPOS]


@router.post("/connect", response_model=GitHubConnectResponse)
async def connect_github(
    workspace_slug: str,
    body: GitHubConnectRequest,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    """Save a GitHub PAT and return the list of accessible repos."""
    workspace, _ = member_info

    client = GitHubClient(body.token)
    try:
        gh_user = await client.get_authenticated_user()
        raw_repos = await client.list_repos()
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        await client.close()

    # Upsert integration
    result = await db.execute(
        select(Integration).where(
            Integration.workspace_id == workspace.id,
            Integration.provider == "github",
        )
    )
    integration = result.scalar_one_or_none()
    if integration:
        integration.access_token = body.token
        integration.external_id = gh_user.get("login")
        integration.is_active = True
    else:
        integration = Integration(
            workspace_id=workspace.id,
            provider="github",
            external_id=gh_user.get("login"),
            access_token=body.token,
            is_active=True,
        )
        db.add(integration)

    await db.flush()

    repos = [
        GitHubRepoItem(
            full_name=r["full_name"],
            name=r["name"],
            description=r.get("description"),
            private=r.get("private", False),
            default_branch=r.get("default_branch", "main"),
            stars=r.get("stargazers_count", 0),
            updated_at=r.get("updated_at"),
        )
        for r in raw_repos[:100]  # cap at 100 for response size
    ]

    return GitHubConnectResponse(
        integration_id=integration.id,
        github_username=gh_user.get("login", ""),
        repos=repos,
    )


@router.get("/status")
async def github_status(
    workspace_slug: str,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    """Check if GitHub is connected for this workspace."""
    workspace, _ = member_info
    result = await db.execute(
        select(Integration).where(
            Integration.workspace_id == workspace.id,
            Integration.provider == "github",
            Integration.is_active.is_(True),
        )
    )
    integration = result.scalar_one_or_none()
    if not integration:
        return {"connected": False}
    return {"connected": True, "github_username": integration.external_id}


@router.post("/link-repo")
async def link_repo(
    workspace_slug: str,
    body: GitHubLinkRepoRequest,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    """Link a GitHub repo to an existing project."""
    workspace, _ = member_info

    result = await db.execute(
        select(Project).where(
            Project.id == body.project_id,
            Project.workspace_id == workspace.id,
        )
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    # Clean repo name - handle both "owner/repo" and full GitHub URLs
    repo_name = body.repo_full_name.strip()
    
    # If it's a full GitHub URL, extract owner/repo
    if "github.com/" in repo_name:
        import re
        match = re.search(r"github\.com/([^/]+/[^/\?#]+)", repo_name)
        if match:
            repo_name = match.group(1)
    
    # Remove trailing .git if present
    repo_name = repo_name.rstrip("/").removesuffix(".git")

    project.github_repo_full_name = repo_name
    await db.flush()
    return {"project_id": project.id, "repo_full_name": repo_name}


@router.post("/sync/{project_id}", response_model=SyncTriggerResponse)
async def trigger_sync(
    workspace_slug: str,
    project_id: str,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    """Trigger GitHub data ingestion for a project."""
    # Prevent overlapping syncs from inserting the same commits and PRs.
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:project_id, 0))"),
        {"project_id": project_id},
    )

    workspace, _ = member_info

    # Get project
    result = await db.execute(
        select(Project).where(
            Project.id == project_id,
            Project.workspace_id == workspace.id,
        ).execution_options(populate_existing=True)
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    if not project.github_repo_full_name:
        raise HTTPException(status_code=400, detail="No GitHub repo linked to this project")

    # Get integration token (optional for public repos — falls back to server GITHUB_TOKEN or anonymous public API)
    result = await db.execute(
        select(Integration).where(
            Integration.workspace_id == workspace.id,
            Integration.provider == "github",
            Integration.is_active.is_(True),
        )
    )
    integration = result.scalar_one_or_none()
    settings = get_settings()
    token = (integration.access_token if integration else None) or (settings.GITHUB_TOKEN.strip() or None)
    sync_mode = (
        "workspace_token"
        if (integration and integration.access_token)
        else ("server_token" if token else "public_anonymous")
    )

    service = GitHubIngestionService(db)
    try:
        summary = await service.ingest(project, token)
        if token:
            await service.backfill_missing_commit_files(
                project, token, max_commits=40, max_prs=15
            )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Ingestion failed: {str(e)}")

    from app.agents.project_intelligence import invalidate_project_intelligence_cache

    invalidate_project_intelligence_cache(project.id)

    return SyncTriggerResponse(
        project_id=project.id,
        commits_ingested=summary["commits"],
        prs_ingested=summary["pull_requests"],
        issues_ingested=summary["issues"],
        skipped_commits=summary["skipped_commits"],
        synced_at=datetime.now(UTC),
        sync_mode=sync_mode,
    )


async def _run_project_sync_job(
    job_id: str,
    project_id: str,
    token: str | None,
    auto_build_graph: bool = False,
) -> None:
    async with AsyncSessionLocal() as status_db:
        job = (
            await status_db.execute(select(ProjectSyncJob).where(ProjectSyncJob.id == job_id))
        ).scalar_one_or_none()
        if not job:
            return
        job.status = "running"
        job.stage = "fetching"
        job.progress = 3
        job.message = "Starting fast parallel GitHub sync"
        job.started_at = datetime.now(UTC)
        await status_db.commit()

    async def report_sync_progress(progress: int, stage: str, message: str) -> None:
        scaled = min(progress, 82) if auto_build_graph else min(progress, 98)
        async with AsyncSessionLocal() as p_db:
            j = (
                await p_db.execute(select(ProjectSyncJob).where(ProjectSyncJob.id == job_id))
            ).scalar_one_or_none()
            if j and j.status == "running":
                j.progress = max(j.progress, scaled)
                j.stage = stage
                j.message = message
                await p_db.commit()

    try:
        async with AsyncSessionLocal() as sync_db:
            project = (
                await sync_db.execute(select(Project).where(Project.id == project_id))
            ).scalar_one_or_none()
            if not project:
                raise ValueError("Project not found")
            svc = GitHubIngestionService(sync_db)
            summary = await svc.ingest(project, token, progress_callback=report_sync_progress)
            if token:
                await svc.backfill_missing_commit_files(
                    project, token, max_commits=40, max_prs=15
                )
            await sync_db.commit()

            # Sync linked Jira project in the same pass when configured or backed by an allowlisted public Jira instance
            if project.jira_project_key:
                jira_integration = (
                    await sync_db.execute(
                        select(Integration).where(
                            Integration.workspace_id == project.workspace_id,
                            Integration.provider == "jira",
                            Integration.is_active.is_(True),
                        )
                    )
                ).scalar_one_or_none()

                jira_site_url: str | None = None
                jira_email = ""
                jira_token = ""
                jira_public = False

                if jira_integration:
                    try:
                        j_meta = json.loads(jira_integration.meta or "{}")
                    except json.JSONDecodeError:
                        j_meta = {}
                    jira_site_url = j_meta.get("site_url")
                    jira_email = j_meta.get("email", "")
                    jira_token = jira_integration.access_token or ""
                    jira_public = bool(j_meta.get("public_mode")) or (
                        bool(jira_site_url) and is_public_jira_site(str(jira_site_url)) and not jira_token
                    )

                public_fallback = resolve_public_jira_site_for_project(project)
                if public_fallback and (not jira_site_url or (not jira_public and not jira_token)):
                    jira_site_url = public_fallback
                    jira_email = ""
                    jira_token = ""
                    jira_public = True

                if jira_site_url and (jira_public or jira_token):
                    await report_sync_progress(
                        76,
                        "syncing_jira",
                        f"Syncing Jira issues & releases for {project.jira_project_key}",
                    )
                    j_client = JiraClient(
                        jira_site_url,
                        jira_email,
                        jira_token,
                        public_mode=jira_public,
                    )
                    try:
                        jira_count = await JiraIngestionService(sync_db).ingest(project, j_client)
                        if not jira_integration and jira_public:
                            sync_db.add(
                                Integration(
                                    workspace_id=project.workspace_id,
                                    provider="jira",
                                    external_id=f"Public Jira ({jira_site_url})",
                                    access_token="",
                                    meta=json.dumps(
                                        {
                                            "site_url": jira_site_url,
                                            "email": "",
                                            "public_mode": True,
                                        }
                                    ),
                                    is_active=True,
                                    synced_at=datetime.now(UTC),
                                )
                            )
                        elif jira_integration:
                            jira_integration.synced_at = datetime.now(UTC)
                        await sync_db.commit()
                        summary = {**summary, "jira_issues_ingested": jira_count}
                    except Exception as j_exc:
                        await sync_db.rollback()
                        summary = {**summary, "jira_warning": str(j_exc)}
                    finally:
                        await j_client.close()

        if auto_build_graph:
            await report_sync_progress(84, "building_graph", "Updating Neo4j Knowledge Graph")

            async def report_graph_progress(g_prog: int, _g_stage: str, g_msg: str) -> None:
                scaled = 84 + int(0.15 * min(g_prog, 100))
                async with AsyncSessionLocal() as p_db:
                    j = (
                        await p_db.execute(select(ProjectSyncJob).where(ProjectSyncJob.id == job_id))
                    ).scalar_one_or_none()
                    if j and j.status == "running":
                        j.progress = max(j.progress, min(scaled, 99))
                        j.stage = "building_graph"
                        j.message = f"Graph: {g_msg}"
                        await p_db.commit()

            async with AsyncSessionLocal() as g_db:
                g_svc = GraphConstructionService(g_db)
                await g_svc.delete_project_graph(project_id)
                g_stats = await g_svc.build_project_graph(
                    project_id,
                    progress_callback=report_graph_progress,
                )
                summary = {**summary, "graph_stats": g_stats}

        async with AsyncSessionLocal() as finish_db:
            job = (
                await finish_db.execute(select(ProjectSyncJob).where(ProjectSyncJob.id == job_id))
            ).scalar_one_or_none()
            if job:
                job.status = "completed"
                job.progress = 100
                job.stage = "completed"
                job.message = "Sync & Graph ready" if auto_build_graph else "GitHub sync completed"
                job.summary = json.dumps(summary)
                job.finished_at = datetime.now(UTC)
                await finish_db.commit()
        from app.agents.project_intelligence import invalidate_project_intelligence_cache

        invalidate_project_intelligence_cache(project_id)
    except Exception as exc:
        async with AsyncSessionLocal() as fail_db:
            job = (
                await fail_db.execute(select(ProjectSyncJob).where(ProjectSyncJob.id == job_id))
            ).scalar_one_or_none()
            if job:
                job.status = "failed"
                job.stage = "failed"
                job.message = "Sync failed"
                job.error = str(exc)
                job.finished_at = datetime.now(UTC)
                await fail_db.commit()


def _serialize_sync_job(job: ProjectSyncJob) -> SyncJobResponse:
    return SyncJobResponse(
        job_id=str(job.id),
        project_id=str(job.project_id),
        status=job.status,
        progress=job.progress,
        stage=job.stage,
        message=job.message,
        error=job.error,
        summary=json.loads(job.summary) if job.summary else None,
        sync_mode=job.sync_mode,
        auto_build_graph=job.auto_build_graph,
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
    )


@router.post("/sync/{project_id}/start", response_model=SyncJobResponse, status_code=status.HTTP_202_ACCEPTED)
async def start_async_sync(
    workspace_slug: str,
    project_id: str,
    background_tasks: BackgroundTasks,
    auto_build_graph: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    """Queue a fast background GitHub sync (and optional Neo4j graph rebuild) without HTTP timeout."""
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:project_id, 3))"),
        {"project_id": project_id},
    )
    workspace, _ = member_info
    project = (
        await db.execute(
            select(Project).where(Project.id == project_id, Project.workspace_id == workspace.id)
        )
    ).scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    if not project.github_repo_full_name:
        raise HTTPException(status_code=400, detail="No GitHub repo linked to this project")

    active_job = (
        await db.execute(
            select(ProjectSyncJob)
            .where(
                ProjectSyncJob.project_id == project.id,
                ProjectSyncJob.status.in_(("queued", "running")),
            )
            .order_by(ProjectSyncJob.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if active_job:
        return _serialize_sync_job(active_job)

    integration = (
        await db.execute(
            select(Integration).where(
                Integration.workspace_id == workspace.id,
                Integration.provider == "github",
                Integration.is_active.is_(True),
            )
        )
    ).scalar_one_or_none()
    settings = get_settings()
    token = (integration.access_token if integration else None) or (settings.GITHUB_TOKEN.strip() or None)
    sync_mode = (
        "workspace_token"
        if (integration and integration.access_token)
        else ("server_token" if token else "public_anonymous")
    )

    job = ProjectSyncJob(
        project_id=project.id,
        sync_mode=sync_mode,
        auto_build_graph=auto_build_graph,
        message="Fast GitHub sync queued.",
    )
    db.add(job)
    await db.flush()
    await db.commit()
    background_tasks.add_task(_run_project_sync_job, str(job.id), str(project.id), token, auto_build_graph)
    return _serialize_sync_job(job)


@router.get("/sync/job/{job_id}", response_model=SyncJobResponse)
async def get_sync_job_status(
    workspace_slug: str,
    job_id: str,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    workspace, _ = member_info
    job = (
        await db.execute(
            select(ProjectSyncJob)
            .join(Project, ProjectSyncJob.project_id == Project.id)
            .where(ProjectSyncJob.id == job_id, Project.workspace_id == workspace.id)
        )
    ).scalar_one_or_none()
    if not job:
        raise HTTPException(status_code=404, detail="Sync job not found.")
    return _serialize_sync_job(job)


@router.get("/sync/project/{project_id}/status", response_model=SyncJobResponse | None)
async def latest_project_sync_status(
    workspace_slug: str,
    project_id: str,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    workspace, _ = member_info
    job = (
        await db.execute(
            select(ProjectSyncJob)
            .join(Project, ProjectSyncJob.project_id == Project.id)
            .where(ProjectSyncJob.project_id == project_id, Project.workspace_id == workspace.id)
            .order_by(ProjectSyncJob.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    return _serialize_sync_job(job) if job else None


@router.get("/sync-status/{project_id}", response_model=SyncStatusResponse)
async def sync_status(
    workspace_slug: str,
    project_id: str,
    db: AsyncSession = Depends(get_db),
    member_info: tuple = Depends(get_workspace_member),
):
    """Get sync status and ingestion counts for a project."""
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

    commit_count = await db.scalar(
        select(func.count()).where(Commit.project_id == project.id)
    )
    pr_count = await db.scalar(
        select(func.count()).where(PullRequest.project_id == project.id)
    )
    issue_count = await db.scalar(
        select(func.count()).where(Issue.project_id == project.id)
    )

    return SyncStatusResponse(
        project_id=project.id,
        repo_full_name=project.github_repo_full_name,
        synced_at=project.synced_at,
        commit_count=commit_count or 0,
        pr_count=pr_count or 0,
        issue_count=issue_count or 0,
    )
