import uuid
from datetime import datetime

from pydantic import BaseModel


class GitHubConnectRequest(BaseModel):
    token: str  # Personal Access Token


class GitHubRepoItem(BaseModel):
    full_name: str
    name: str
    description: str | None
    private: bool
    default_branch: str
    stars: int
    updated_at: str | None


class GitHubConnectResponse(BaseModel):
    integration_id: uuid.UUID
    github_username: str
    repos: list[GitHubRepoItem]


class GitHubLinkRepoRequest(BaseModel):
    project_id: uuid.UUID
    repo_full_name: str


class SyncStatusResponse(BaseModel):
    project_id: uuid.UUID
    repo_full_name: str | None
    synced_at: datetime | None
    commit_count: int
    pr_count: int
    issue_count: int


class PublicPresetRepo(BaseModel):
    name: str
    full_name: str
    stack: str
    description: str
    jira_site_url: str | None = None
    jira_project_key: str | None = None


class SyncTriggerResponse(BaseModel):
    project_id: uuid.UUID
    commits_ingested: int
    prs_ingested: int
    issues_ingested: int
    skipped_commits: int
    synced_at: datetime
    sync_mode: str = "workspace_token"


class SyncJobResponse(BaseModel):
    job_id: str
    project_id: str
    status: str
    progress: int
    stage: str
    message: str
    error: str | None = None
    summary: dict | None = None
    sync_mode: str = "workspace_token"
    auto_build_graph: bool = False
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
