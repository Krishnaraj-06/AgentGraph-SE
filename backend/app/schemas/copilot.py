from datetime import datetime
from typing import Literal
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
    ]
    id: str
    title: str
    detail: str | None = None


class CopilotChatRequest(BaseModel):
    message: str
    project_id: str | None = None
    conversation_history: list[ChatMessage] = Field(default_factory=list)
    include_graph_context: bool = True


class CopilotChatResponse(BaseModel):
    answer: str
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

