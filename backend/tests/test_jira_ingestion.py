import uuid
from datetime import timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from pydantic import ValidationError

from app.ingestion.jira_ingestion import JiraIngestionService
from app.schemas.jira import JiraConnectRequest


@pytest.mark.asyncio
async def test_jira_issues_are_normalized_and_upserted():
    project = SimpleNamespace(id=uuid.uuid4(), jira_project_key="PAY")
    jira_issue = {
        "id": "1042",
        "key": "PAY-42",
        "fields": {
            "summary": "Slow graph build",
            "description": {
                "type": "doc",
                "content": [
                    {"type": "paragraph", "content": [{"type": "text", "text": "It times out"}]}
                ],
            },
            "status": {"name": "In Progress", "statusCategory": {"key": "indeterminate"}},
            "priority": {"name": "High"},
            "issuetype": {"name": "Bug"},
            "assignee": {"displayName": "Developer"},
            "reporter": {"displayName": "Reporter"},
            "created": "2026-10-14T10:00:00.000+0000",
            "updated": "2026-10-14T11:00:00.000+0000",
            "resolution": None,
        },
    }
    db = SimpleNamespace(
        execute=AsyncMock(
            return_value=SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))
        ),
        add=Mock(),
        flush=AsyncMock(),
    )
    client = SimpleNamespace(
        site_url="https://example.atlassian.net",
        get_project_issues=AsyncMock(return_value=[jira_issue]),
    )

    count = await JiraIngestionService(db).ingest(project, client)

    issue = db.add.call_args.args[0]
    assert count == 1
    assert issue.source == "jira"
    assert issue.issue_key == "PAY-42"
    assert issue.description == "It times out"
    assert issue.status == "In Progress"
    assert issue.is_closed is False
    assert issue.url.endswith("/browse/PAY-42")
    assert issue.created_at.tzinfo == timezone.utc


def test_jira_connection_rejects_non_atlassian_hosts():
    with pytest.raises(ValidationError):
        JiraConnectRequest(
            site_url="http://127.0.0.1:8080",
            email="dev@example.com",
            api_token="not-a-real-token",
        )
