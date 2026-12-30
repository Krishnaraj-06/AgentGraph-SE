from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class ChatMessage(BaseModel):
    role: Literal["user", "assistant", "system"]
    content: str
    created_at: datetime = Field(default_factory=datetime.utcnow)


class CopilotEvidence(BaseModel):
    type: Literal[
        "commit",
        "pull_request",
        "issue",
        "graph_node",
        "graph_relationship",
        "file",
        "developer",
        "project",
        "theme",
        "health_check",
        "next_step",
    ]
    id: str
    title: str
    detail: str | None = None


class CopilotKeyFact(BaseModel):
    label: str
    value: str
    tone: Literal["default", "positive", "warning", "danger", "info"] = "default"


class CopilotProofCard(BaseModel):
    type: Literal[
        "commit",
        "pull_request",
        "issue",
        "file",
        "developer",
        "theme",
        "health_check",
        "next_step",
        "graph_node",
        "project",
    ]
    id: str
    title: str
    subtitle: str | None = None
    excerpt: str | None = None
    status: str | None = None
    url: str | None = None
    files: list[str] = Field(default_factory=list)
    meta: dict[str, Any] = Field(default_factory=dict)


class CopilotChatRequest(BaseModel):
    message: str
    project_id: str | None = None
    conversation_history: list[ChatMessage] = Field(default_factory=list)
    include_graph_context: bool = True


class CopilotPendingAction(BaseModel):
    action_type: Literal["push_commit"] = "push_commit"
    title: str
    description: str | None = None
    project_id: str
    project_name: str
    repo_full_name: str
    branch: str
    base_branch: str | None = None
    create_branch: bool = False
    open_pr: bool = False
    pr_title: str | None = None
    file_path: str
    commit_message: str
    content: str
    existing_sha: str | None = None
    diff_preview: str | None = None
    requires_pat_warning: str | None = None


class CopilotExecuteActionRequest(BaseModel):
    action_type: Literal["push_commit"] = "push_commit"
    project_id: str
    branch: str
    base_branch: str | None = None
    create_branch: bool = False
    open_pr: bool = False
    pr_title: str | None = None
    file_path: str
    commit_message: str
    content: str
    existing_sha: str | None = None


class CopilotExecuteActionResponse(BaseModel):
    success: bool
    message: str
    project_id: str
    repo_full_name: str
    branch: str
    commit_sha: str | None = None
    commit_url: str | None = None
    file_path: str | None = None
    file_url: str | None = None
    pr_number: int | None = None
    pr_url: str | None = None


class CopilotChatResponse(BaseModel):
    answer: str
    verdict_badge: str | None = None
    verdict_tone: Literal["positive", "warning", "danger", "info", "neutral"] = "neutral"
    verdict_title: str | None = None
    verbal_answer: str | None = None
    key_facts: list[CopilotKeyFact] = Field(default_factory=list)
    proofs: list[CopilotProofCard] = Field(default_factory=list)
    pending_action: CopilotPendingAction | None = None
    project_id: str | None = None
    project_name: str | None = None
    graph_available: bool = False
    graph_nodes_count: int = 0
    graph_relationships_count: int = 0
    evidence: list[CopilotEvidence] = Field(default_factory=list)
    suggested_followups: list[str] = Field(default_factory=list)


class CopilotProjectContext(BaseModel):
    project_id: str
    project_name: str
    github_repo: str | None = None
    jira_project_key: str | None = None
    synced_at: datetime | None = None
    graph_available: bool = False
    graph_nodes_count: int = 0
    graph_relationships_count: int = 0
    total_commits: int = 0
    total_pull_requests: int = 0
    total_issues: int = 0
    top_contributors: list[str] = Field(default_factory=list)
    sample_prompts: list[str] = Field(default_factory=list)
