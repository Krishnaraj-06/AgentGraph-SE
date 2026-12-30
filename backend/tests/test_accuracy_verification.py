import json
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from app.graph.explorer import build_project_graph_explorer
from app.graph.service import GraphConstructionService
from app.graph.verification import evaluate_project_accuracy
from app.ingestion.github_client import GitHubClient
from app.ingestion.github_ingestion import GitHubIngestionService
from app.ingestion.jira_ingestion import JiraIngestionService
from app.models.engineering import Commit, Issue, Project, PullRequest


@pytest.mark.asyncio
async def test_public_github_client_and_ingestion_work_without_token(monkeypatch):
    captured_auth_headers: list[str | None] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        captured_auth_headers.append(request.headers.get("Authorization"))
        if request.url.path == "/repos/pallets/flask/issues":
            return httpx.Response(200, json=[{"number": 10, "title": "Public issue"}])
        return httpx.Response(200, json=[])

    client = GitHubClient(None)
    assert client.authenticated is False
    assert client.default_max_pages == 3
    await client.close()
    client._http = httpx.AsyncClient(
        base_url="https://api.github.com",
        transport=httpx.MockTransport(handler),
    )
    try:
        issues = await client.get_issues("pallets/flask")
    finally:
        await client.close()

    assert [i["number"] for i in issues] == [10]
    assert all(h is None for h in captured_auth_headers)

    sha = "d" * 40
    now_iso = datetime.now(UTC).isoformat()
    mock_client = SimpleNamespace(
        authenticated=False,
        rate_limit_remaining=55,
        get_repo=AsyncMock(return_value={"default_branch": "main", "description": "Micro web framework", "topics": ["python", "wsgi"]}),
        get_repo_languages=AsyncMock(return_value={"Python": 9000}),
        get_repo_readme=AsyncMock(return_value="Flask web framework"),
        get_commits=AsyncMock(
            return_value=[
                {
                    "sha": sha,
                    "commit": {
                        "message": "fix: handle blueprint URL prefix",
                        "author": {"name": "Maintainer", "email": "m@pallets.dev", "date": now_iso},
                    },
                }
            ]
        ),
        get_commit_detail=AsyncMock(return_value={"stats": {"additions": 5, "deletions": 1}, "files": [{"filename": "src/flask/app.py"}]}),
        get_pull_requests=AsyncMock(return_value=[]),
        get_issues=AsyncMock(return_value=[]),
        close=AsyncMock(),
    )
    monkeypatch.setattr("app.ingestion.github_ingestion.GitHubClient", Mock(return_value=mock_client))
    db = SimpleNamespace(
        execute=AsyncMock(side_effect=[SimpleNamespace(fetchall=lambda: []), None]),
        flush=AsyncMock(),
        add=Mock(),
    )
    project = Project(
        id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        name="Flask",
        github_repo_full_name="pallets/flask",
    )

    summary = await GitHubIngestionService(db).ingest(project, None)
    assert summary["commits"] == 1
    added_commit = db.add.call_args.args[0]
    assert added_commit.sha == sha


@pytest.mark.asyncio
async def test_jira_ingestion_extracts_sprint_epic_and_story_points():
    project = SimpleNamespace(id=uuid.uuid4(), jira_project_key="PAY")
    jira_issue = {
        "id": "2042",
        "key": "PAY-42",
        "fields": {
            "summary": "Verify OAuth token refresh across workers",
            "description": "Ensure token rotation updates distributed locks.",
            "status": {"name": "In Progress", "statusCategory": {"key": "indeterminate"}},
            "priority": {"name": "High"},
            "issuetype": {"name": "Story"},
            "assignee": {"displayName": "Priya Nair"},
            "reporter": {"displayName": "Arjun Mehta"},
            "parent": {"key": "PAY-10", "fields": {"summary": "Enterprise Auth Epic"}},
            "customfield_10020": [{"name": "Sprint 14", "state": "active"}],
            "customfield_10016": 5,
            "created": "2026-12-10T10:00:00.000+0000",
            "updated": "2026-12-12T10:00:00.000+0000",
            "resolution": None,
        },
    }
    db = SimpleNamespace(
        execute=AsyncMock(return_value=SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))),
        add=Mock(),
        flush=AsyncMock(),
    )
    client = SimpleNamespace(
        site_url="https://acme.atlassian.net",
        get_project_issues=AsyncMock(return_value=[jira_issue]),
    )

    count = await JiraIngestionService(db).ingest(project, client)
    assert count == 1
    saved = db.add.call_args.args[0]
    assert saved.sprint_name == "Sprint 14"
    assert saved.epic_key == "PAY-10"
    assert saved.epic_summary == "Enterprise Auth Epic"
    assert saved.story_points == 5.0


@pytest.mark.asyncio
async def test_unified_github_jira_graph_explorer_and_accuracy_verification(monkeypatch):
    now = datetime(2026, 12, 28, 12, 0, 0, tzinfo=UTC)
    pid = uuid.uuid4()
    project = Project(
        id=pid,
        workspace_id=uuid.uuid4(),
        name="PayCore",
        description="Unified payment orchestration service | Topics: fastapi, jira, payments | Languages: Python",
        github_repo_full_name="acme/paycore",
        jira_project_key="PAY",
        default_branch="main",
        created_at=now - timedelta(days=30),
        synced_at=now,
    )
    commits = [
        Commit(
            id=uuid.uuid4(),
            project_id=pid,
            sha="a" * 40,
            message="feat(oauth): rotate refresh keys",
            author_name="Priya Nair",
            author_email="priya@acme.io",
            author_login="priya-n",
            branch="feat/PAY-42-oauth",
            on_default_branch=False,
            committed_at=now - timedelta(days=5),
            additions=120,
            deletions=18,
            changed_files=json.dumps(["app/auth.py", "app/tokens.py"]),
        ),
        Commit(
            id=uuid.uuid4(),
            project_id=pid,
            sha="b" * 40,
            message="test(oauth): cover refresh token reuse for PAY-42",
            author_name="Priya Nair",
            author_email="priya@acme.io",
            author_login="priya-n",
            branch="feat/PAY-42-oauth",
            on_default_branch=False,
            committed_at=now - timedelta(days=4),
            additions=90,
            deletions=5,
            changed_files=json.dumps(["app/auth.py", "app/tokens.py", "tests/test_auth.py"]),
        ),
    ]
    prs = [
        PullRequest(
            id=uuid.uuid4(),
            project_id=pid,
            number=15,
            title="feat: OAuth key rotation",
            body="Hardens refresh flow across workers.",
            state="merged",
            author="priya-n",
            base_branch="main",
            head_branch="feat/PAY-42-oauth",
            created_at=now - timedelta(days=5),
            updated_at=now - timedelta(days=4),
            merged_at=now - timedelta(days=4),
            review_count=0,
            commit_shas=json.dumps(["a" * 40, "b" * 40]),
        )
    ]
    issues = [
        Issue(
            id=uuid.uuid4(),
            project_id=pid,
            source="jira",
            external_id="2042",
            issue_key="PAY-42",
            summary="Verify OAuth token refresh across workers",
            status="Done",
            priority="High",
            issue_type="Story",
            url="https://acme.atlassian.net/browse/PAY-42",
            assignee="Priya Nair",
            reporter="Arjun Mehta",
            sprint_name="Sprint 14",
            epic_key="PAY-10",
            epic_summary="Enterprise Auth Epic",
            story_points=5.0,
            created_at=now - timedelta(days=8),
            updated_at=now - timedelta(days=3),
            is_closed=True,
        ),
        Issue(
            id=uuid.uuid4(),
            project_id=pid,
            source="jira",
            external_id="2043",
            issue_key="PAY-43",
            summary="Add idempotency keys to payout retry queue",
            status="To Do",
            priority="Medium",
            issue_type="Task",
            url="https://acme.atlassian.net/browse/PAY-43",
            assignee="Arjun Mehta",
            sprint_name="Sprint 14",
            created_at=now - timedelta(days=6),
            updated_at=now - timedelta(days=2),
            is_closed=False,
        ),
    ]

    # 1. Verify Neo4j GraphConstructionService emits Sprint, Epic, ASSIGNED_TO, REPORTED & branch REFERENCES
    def _res(rows):
        return SimpleNamespace(
            scalar_one_or_none=lambda: rows[0] if rows else None,
            scalars=lambda: SimpleNamespace(all=lambda: rows),
        )

    db = SimpleNamespace(
        execute=AsyncMock(
            side_effect=[_res([project]), _res(issues), _res(commits), _res(prs)]
        )
    )
    run_query = AsyncMock(return_value=[])
    monkeypatch.setattr("app.graph.service.run_query", run_query)
    stats = await GraphConstructionService(db).build_project_graph(str(pid))
    assert stats["sprints"] == 1
    assert stats["epics"] == 1
    cyphers = "\n".join(call.args[0] for call in run_query.await_args_list)
    assert "IN_SPRINT" in cyphers
    assert "PART_OF" in cyphers
    assert "ASSIGNED_TO" in cyphers
    assert "REPORTED" in cyphers
    assert "REFERENCES" in cyphers

    # 2. Verify Graph Explorer preserves branch-linked PR -> Jira reference and Sprint subtitle
    explorer = build_project_graph_explorer(
        project_id=str(pid),
        project_name=project.name,
        github_repo=project.github_repo_full_name,
        default_branch="main",
        commits=commits,
        prs=prs,
        issues=issues,
        now=now,
    )
    assert any(
        e["source"] == "pr:15" and e["target"] == "issue:PAY-42" and e["type"] == "references"
        for e in explorer["edges"]
    )
    pay42_node = next(n for n in explorer["nodes"] if n["id"] == "issue:PAY-42")
    assert "Sprint 14" in pay42_node["subtitle"]

    # 3. Verify Automated Accuracy & Parity Benchmark passes 100% with 0% hallucinations
    neo4j_snapshot = {
        "nodes": [
            {"id": "p1", "label": "Project", "title": "PayCore"},
            {"id": "c1", "label": "Commit", "title": "a" * 7},
            {"id": "c2", "label": "Commit", "title": "b" * 7},
            {"id": "pr15", "label": "PullRequest", "title": "PR #15"},
            {"id": "i1", "label": "Issue", "title": "PAY-42"},
            {"id": "i2", "label": "Issue", "title": "PAY-43"},
            {"id": "s1", "label": "Sprint", "title": "Sprint 14"},
        ],
        "relationships": [{"source": "c1", "type": "REFERENCES", "target": "i1"}],
    }
    report = evaluate_project_accuracy(
        project=project,
        commits=commits,
        prs=prs,
        issues=issues,
        neo4j_graph=neo4j_snapshot,
        now=now,
    )
    assert report["overall_status"] == "verified"
    assert report["summary"]["parity_passed"] == report["summary"]["parity_total"]
    assert report["summary"]["oracle_passed"] == report["summary"]["oracle_total"]
    assert report["summary"]["accuracy_pct"] == 100.0
    assert report["summary"]["hallucination_rate"] == "0%"


@pytest.mark.asyncio
async def test_project_model_utcnow_and_git_url_normalization():
    from app.models.engineering import utcnow
    from app.api.v1.endpoints.projects import create_project
    from app.schemas.project import ProjectCreateRequest

    dt = utcnow()
    assert dt.tzinfo == UTC

    ws_id = uuid.uuid4()
    db = SimpleNamespace(add=Mock(), flush=AsyncMock())
    created = await create_project(
        workspace_slug="demo",
        body=ProjectCreateRequest(
            name="Decepticon",
            github_repo_full_name="https://github.com/BitterSecurity/Decepticon.git",
        ),
        db=db,
        member_info=(SimpleNamespace(id=ws_id), None),
    )
    assert created.github_repo_full_name == "BitterSecurity/Decepticon"


@pytest.mark.asyncio
async def test_parallel_rest_pagination_and_graphql_pr_batching_and_fast_verification():
    # 1. Parallel Link rel="last" pagination
    pages_requested: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        page = request.url.params.get("page", "1")
        pages_requested.append(page)
        if request.url.path == "/graphql":
            return httpx.Response(
                200,
                json={
                    "data": {
                        "repository": {
                            "pullRequests": {
                                "pageInfo": {"hasNextPage": False, "endCursor": None},
                                "nodes": [
                                    {
                                        "number": 99,
                                        "title": "feat: parallel gql PR",
                                        "body": "Implements PAY-42",
                                        "state": "MERGED",
                                        "merged": True,
                                        "mergedAt": "2026-12-20T12:00:00Z",
                                        "createdAt": "2026-12-19T12:00:00Z",
                                        "updatedAt": "2026-12-20T12:00:00Z",
                                        "baseRefName": "main",
                                        "headRefName": "feat/gql",
                                        "mergeCommit": {"oid": "f" * 40},
                                        "author": {"login": "alice"},
                                        "reviews": {"totalCount": 3},
                                        "commits": {"nodes": [{"commit": {"oid": "e" * 40}}]},
                                    }
                                ],
                            }
                        }
                    }
                },
            )
        if page == "1":
            items = [{"sha": f"{i:040x}"} for i in range(100)]
            return httpx.Response(
                200,
                headers={"Link": '<https://api.github.com/repos/a/b/commits?per_page=100&page=3>; rel="last"'},
                json=items,
            )
        return httpx.Response(200, json=[{"sha": f"{int(page) * 100:040x}"}])

    client = GitHubClient("tok-123")
    await client.close()
    client._http = httpx.AsyncClient(
        base_url="https://api.github.com",
        transport=httpx.MockTransport(handler),
    )
    try:
        commits = await client.get_commits("a/b")
        gql_prs = await client.get_pull_requests_graphql("a/b")
    finally:
        await client.close()

    assert len(commits) == 102
    assert set(pages_requested[:3]) == {"1", "2", "3"}
    assert gql_prs is not None and len(gql_prs) == 1
    assert gql_prs[0]["_graphql_reviews_count"] == 3
    assert gql_prs[0]["_graphql_commit_shas"] == ["e" * 40]

    # 2. Verification accepts lightweight neo4j_counts and reports duration_ms
    now = datetime(2026, 12, 30, 12, 0, 0, tzinfo=UTC)
    pid = uuid.uuid4()
    proj = Project(
        id=pid,
        workspace_id=uuid.uuid4(),
        name="FastCheck",
        github_repo_full_name="a/b",
        created_at=now,
        synced_at=now,
    )
    c1 = Commit(
        id=uuid.uuid4(),
        project_id=pid,
        sha="c" * 40,
        message="feat: core engine",
        author_name="Dev",
        author_email="d@example.com",
        committed_at=now,
        changed_files=json.dumps(["src/main.py"]),
    )
    rep = evaluate_project_accuracy(
        project=proj,
        commits=[c1],
        prs=[],
        issues=[],
        neo4j_counts={
            "counts_by_label": {"Project": 1, "Commit": 1, "File": 1},
            "total_nodes": 3,
            "total_relationships": 3,
        },
        now=now,
    )
    assert rep["overall_status"] == "verified"
    assert isinstance(rep["summary"]["duration_ms"], float)
