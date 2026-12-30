import uuid
from datetime import UTC
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from pydantic import ValidationError

from app.ingestion.jira_client import JiraClient
from app.ingestion.jira_ingestion import JiraIngestionService, _extract_sprint_name
from app.schemas.jira import JiraConnectRequest, JiraManualIssueRequest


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
    assert issue.created_at.tzinfo == UTC


def test_jira_connection_rejects_non_atlassian_hosts():
    for bad_url in (
        "http://127.0.0.1:8080",
        "https://evil.example.com",
        "http://issues.apache.org/jira",
        "https://issues.apache.org/something-else",
    ):
        with pytest.raises(ValidationError):
            JiraConnectRequest(
                site_url=bad_url,
                email="dev@example.com",
                api_token="not-a-real-token",
            )


def test_public_jira_connection_allows_apache_without_token_and_enforces_cloud_creds():
    public_req = JiraConnectRequest(site_url="https://issues.apache.org/jira/")
    assert public_req.public_mode is True
    assert public_req.site_url == "https://issues.apache.org/jira"

    with pytest.raises(ValidationError):
        JiraConnectRequest(site_url="https://acme.atlassian.net", email="", api_token="")


@pytest.mark.asyncio
async def test_public_jira_v2_sprint_fixversions_and_string_description():
    project = SimpleNamespace(id=uuid.uuid4(), jira_project_key="ZOOKEEPER")
    jira_issue = {
        "id": "135001",
        "key": "ZOOKEEPER-5106",
        "fields": {
            "summary": "Upgrade Netty dependency",
            "description": "Plain Jira Server v2 description text",
            "status": {"name": "Resolved", "statusCategory": {"key": "done"}},
            "priority": {"name": "Major"},
            "issuetype": {"name": "Improvement"},
            "assignee": {"displayName": "Andor Molnar"},
            "reporter": {"displayName": "Contributor"},
            "fixVersions": [{"name": "3.11.0", "released": False}],
            "created": "2026-09-01T10:00:00.000+0000",
            "updated": "2026-09-05T11:00:00.000+0000",
            "resolution": {"name": "Fixed"},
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
        site_url="https://issues.apache.org/jira",
        get_project_issues=AsyncMock(return_value=[jira_issue]),
    )

    count = await JiraIngestionService(db).ingest(project, client)
    issue = db.add.call_args.args[0]
    assert count == 1
    assert issue.issue_key == "ZOOKEEPER-5106"
    assert issue.description == "Plain Jira Server v2 description text"
    assert issue.sprint_name == "Release 3.11.0"
    assert issue.is_closed is True
    assert _extract_sprint_name({"fixVersions": [{"name": "3.9.4", "released": True}]}) == "Release 3.9.4"


@pytest.mark.asyncio
async def test_public_jira_client_uses_v2_and_fetches_referenced_keys():
    client = JiraClient("https://issues.apache.org/jira", public_mode=True)
    assert client.public_mode is True
    assert client.api_version == "2"
    assert "Authorization" not in client._http.headers

    calls: list[tuple[str, dict | None]] = []

    async def fake_get(path: str, params=None):
        calls.append((path, params))
        if path == "/rest/api/2/serverInfo":
            return {"serverTitle": "Apache Jira", "version": "8.20.10"}
        if params and params.get("jql", "").startswith("key in"):
            return {
                "issues": [{"id": "2", "key": "ZOOKEEPER-4900", "fields": {"summary": "Referenced fix"}}]
            }
        return {
            "total": 1,
            "issues": [{"id": "1", "key": "ZOOKEEPER-5106", "fields": {"summary": "Latest issue"}}],
        }

    client._get = fake_get  # type: ignore[method-assign]
    info = await client.get_current_user()
    assert info["publicMode"] is True

    issues = await client.get_project_issues("ZOOKEEPER", reference_keys=["ZOOKEEPER-4900"])
    await client.close()

    keys = [i["key"] for i in issues]
    assert keys == ["ZOOKEEPER-5106", "ZOOKEEPER-4900"]
    assert any(path == "/rest/api/2/search" for path, _ in calls)


def test_manual_jira_issue_request_validation():
    req = JiraManualIssueRequest(
        issue_key="att-12",
        summary="  Fix face verification latency  ",
        sprint_name="Sprint 2",
    )
    assert req.issue_key == "ATT-12"
    assert req.summary == "Fix face verification latency"

    with pytest.raises(ValidationError):
        JiraManualIssueRequest(issue_key="notvalidkey", summary="Missing dash")
