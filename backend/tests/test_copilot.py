import uuid
from unittest.mock import AsyncMock, MagicMock, patch
import pytest
from app.agents.copilot_orchestrator import CopilotOrchestrator
from app.models.engineering import Project
from app.schemas.copilot import (
    ChatMessage,
    CopilotChatRequest,
    CopilotChatResponse,
    CopilotEvidence,
)


@pytest.mark.asyncio
async def test_copilot_schema_validation():
    req = CopilotChatRequest(
        message="What is in the knowledge graph?",
        project_id="test-id",
        conversation_history=[
            ChatMessage(role="user", content="Hello"),
            ChatMessage(role="assistant", content="Hi! How can I help?"),
        ],
    )
    assert req.message == "What is in the knowledge graph?"
    assert req.project_id == "test-id"
    assert len(req.conversation_history) == 2


@pytest.mark.asyncio
async def test_copilot_extractive_reasoning_graph():
    mock_db = AsyncMock()
    orchestrator = CopilotOrchestrator(mock_db)

    project = Project(
        id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        name="AgentGraph-SE",
        github_repo_full_name="org/agentgraph",
        jira_project_key="AG",
    )

    repo_data = {
        "total_commits": 42,
        "commits_last_7d": 12,
        "contributors": [{"name": "Alice", "email": "alice@example.com", "commits": 25}],
        "recent_commits": [
            {"sha": "a1b2c3d", "author": "Alice", "message": "Initial graph setup", "additions": 100, "deletions": 10}
        ],
        "recent_prs": [],
        "open_prs": 1,
        "merged_prs": 5,
    }
    sprint_data = {
        "total_issues": 10,
        "open_issues": 3,
        "closed_issues": 7,
        "blockers": [{"key": "AG-101", "summary": "Payment failure", "priority": "High", "status": "In Progress", "assignee": "Alice"}],
        "sample_open_issues": [{"key": "AG-101", "summary": "Payment failure", "status": "In Progress", "priority": "High", "assignee": "Alice"}],
    }
    graph_data = {
        "neo4j_available": True,
        "total_nodes": 150,
        "total_relationships": 320,
        "nodes_by_label": {"Commit": 42, "Developer": 4, "File": 80, "Issue": 10},
        "relationships_by_type": {"AUTHORED": 42, "MODIFIED": 200, "REFERENCES": 15},
        "issue_references": [{"commit_sha": "a1b2c3d", "commit_message": "Fix AG-101 issue", "author": "Alice", "issue_key": "AG-101", "issue_summary": "Payment failure", "issue_status": "In Progress"}],
        "developer_collaboration": [{"dev1": "Alice", "dev2": "Bob", "collaborations": 12}],
        "top_hotspots": [{"path": "backend/app/main.py", "modifications": 18}],
    }

    # Test graph query
    answer = orchestrator._extractive_reasoning(
        user_msg="What is in the knowledge graph?",
        project=project,
        repo_data=repo_data,
        sprint_data=sprint_data,
        graph_data=graph_data,
    )
    assert "Knowledge Graph Overview" in answer
    assert "150 nodes" in answer
    assert "320 relationships" in answer
    assert ":REFERENCES" in answer

    # Test developer query
    dev_answer = orchestrator._extractive_reasoning(
        user_msg="Who are the developers on this project?",
        project=project,
        repo_data=repo_data,
        sprint_data=sprint_data,
        graph_data=graph_data,
    )
    assert "Alice" in dev_answer
    assert "Bob" in dev_answer

    # Test blockers query
    blocker_answer = orchestrator._extractive_reasoning(
        user_msg="Why is the sprint at risk and what is blocking?",
        project=project,
        repo_data=repo_data,
        sprint_data=sprint_data,
        graph_data=graph_data,
    )
    assert "AG-101" in blocker_answer
    assert "Payment failure" in blocker_answer

    # Test specific issue lookup
    issue_answer = orchestrator._extractive_reasoning(
        user_msg="What is the status of AG-101?",
        project=project,
        repo_data=repo_data,
        sprint_data=sprint_data,
        graph_data=graph_data,
    )
    assert "AG-101" in issue_answer
    assert "Payment failure" in issue_answer
    assert "REFERENCES" in issue_answer

