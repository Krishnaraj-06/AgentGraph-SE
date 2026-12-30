from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.agents.copilot_orchestrator import CopilotOrchestrator
from app.agents.graph_agent import GraphAgent
from app.agents.project_intelligence import (
    assemble_project_intelligence,
    invalidate_project_intelligence_cache,
    load_and_build_project_intelligence,
    retrieve_query_context,
)
from app.models.engineering import Commit, Issue, Project, PullRequest
from app.schemas.copilot import (
    ChatMessage,
    CopilotChatRequest,
    CopilotEvidence,
)


def _make_sample_intelligence():
    now = datetime(2026, 1, 15, 12, 0, 0, tzinfo=timezone.utc)
    project_id = uuid.uuid4()
    project = Project(
        id=project_id,
        workspace_id=uuid.uuid4(),
        name="AttendIQ",
        github_repo_full_name="org/attendiq",
        default_branch="master",
        jira_project_key="ATT",
        synced_at=now - timedelta(hours=2),
    )

    # Include deliberate duplicate SHA rows and alias/noreply identities
    c1 = Commit(
        id=uuid.uuid4(),
        project_id=project_id,
        sha="a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2",
        message="feat: add Face verification pipeline",
        author_name="Krishnaraj Singh",
        author_email="krish@example.com",
        author_login="krishnaraj-06",
        branch="master",
        committed_at=datetime(2025, 10, 5, 10, 0, 0, tzinfo=timezone.utc),
        additions=120,
        deletions=10,
        changed_files='["backend/face_verify.py", "backend/models/face.py"]',
    )
    c1_dup_less_detail = Commit(
        id=uuid.uuid4(),
        project_id=project_id,
        sha="a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2",
        message="feat: add Face verification pipeline",
        author_name="Krishnaraj Singh",
        author_email="krish@example.com",
        author_login=None,
        branch=None,
        committed_at=datetime(2025, 10, 5, 10, 0, 0, tzinfo=timezone.utc),
        additions=120,
        deletions=10,
        changed_files=None,
    )
    c2 = Commit(
        id=uuid.uuid4(),
        project_id=project_id,
        sha="b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3",
        message="fix: add JWT auth guard (PR #3) fixes #4",
        author_name="Krishnaraj-06",
        author_email="12345+krishnaraj-06@users.noreply.github.com",
        author_login="krishnaraj-06",
        branch="feat/jwt-auth",
        committed_at=datetime(2025, 11, 20, 14, 0, 0, tzinfo=timezone.utc),
        additions=80,
        deletions=15,
        changed_files='["backend/auth.py", "frontend/src/lib/auth.ts"]',
    )
    c3 = Commit(
        id=uuid.uuid4(),
        project_id=project_id,
        sha="c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4",
        message="New changes",
        author_name="Nandraj",
        author_email="nandraj@example.com",
        author_login="nandrajsingh05",
        branch="master",
        committed_at=now - timedelta(days=5),
        additions=15,
        deletions=3,
        changed_files=None,
    )
    c4 = Commit(
        id=uuid.uuid4(),
        project_id=project_id,
        sha="d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5",
        message="feat: improve Face verification threshold tuning",
        author_name="Krishnaraj Singh",
        author_email="krish@example.com",
        author_login="krishnaraj-06",
        branch="master",
        committed_at=now - timedelta(days=3),
        additions=40,
        deletions=12,
        changed_files='["backend/face_verify.py"]',
    )

    pr3 = PullRequest(
        id=uuid.uuid4(),
        project_id=project_id,
        number=3,
        title="Add JWT auth guard",
        body="Fixes #4 by enforcing JWT validation middleware.",
        state="merged",
        author="krishnaraj-06",
        base_branch="master",
        head_branch="feat/jwt-auth",
        created_at=datetime(2025, 11, 19, 10, 0, 0, tzinfo=timezone.utc),
        updated_at=datetime(2025, 11, 20, 15, 0, 0, tzinfo=timezone.utc),
        merged_at=datetime(2025, 11, 20, 15, 0, 0, tzinfo=timezone.utc),
        review_count=0,
        commit_shas='["b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3"]',
        merge_commit_sha=None,
    )

    issue4 = Issue(
        id=uuid.uuid4(),
        project_id=project_id,
        source="github",
        external_id="4",
        issue_key="#4",
        summary="security: add JWT authentication to endpoints",
        description="Protect admin endpoints with JWT verification.",
        status="closed",
        priority="High",
        assignee="krishnaraj-06",
        is_closed=True,
        created_at=datetime(2025, 11, 18, 9, 0, 0, tzinfo=timezone.utc),
        updated_at=datetime(2025, 11, 20, 15, 5, 0, tzinfo=timezone.utc),
    )
    issue5 = Issue(
        id=uuid.uuid4(),
        project_id=project_id,
        source="github",
        external_id="5",
        issue_key="#5",
        summary="blocker: camera permissions fail on iOS Safari",
        description="Face verification video feed stalls on iOS 17.",
        status="open",
        priority="High",
        assignee="nandrajsingh05",
        is_closed=False,
        created_at=now - timedelta(days=10),
        updated_at=now - timedelta(days=2),
    )

    # Simulate partial GitHub token where branch protection cannot be verified -> Unknown
    live_github = {
        "default_branch": "master",
        "default_branch_shas": {
            "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2",
            "b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3",
            "c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4",
            "d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5",
        },
        "pr_details": {
            3: {
                "merge_commit_sha": None,
                "commit_shas": ["b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3"],
                "commit_signatures": [],
                "review_count": 0,
            }
        },
        "branches": [{"name": "master", "protected": False, "last_commit_at": now.isoformat(), "ahead_by": 0}],
        "classic_protection": {"status": "forbidden", "reason": "Missing repo admin permissions (HTTP 403)."},
        "branch_rules": {"status": "forbidden", "rules": []},
    }

    intelligence = assemble_project_intelligence(
        project=project,
        commits=[c1, c1_dup_less_detail, c2, c3, c4],
        prs=[pr3],
        issues=[issue4, issue5],
        live_github=live_github,
        now=now,
    )
    return project, intelligence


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
    ev = CopilotEvidence(
        type="health_check",
        id="branch-protection",
        title="Branch protection: Unknown",
        detail="Missing repository admin permission",
    )
    assert req.message == "What is in the knowledge graph?"
    assert req.project_id == "test-id"
    assert len(req.conversation_history) == 2
    assert ev.type == "health_check"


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

    dev_answer = orchestrator._extractive_reasoning(
        user_msg="Who are the developers on this project?",
        project=project,
        repo_data=repo_data,
        sprint_data=sprint_data,
        graph_data=graph_data,
    )
    assert "Alice" in dev_answer
    assert "Bob" in dev_answer

    blocker_answer = orchestrator._extractive_reasoning(
        user_msg="Why is the sprint at risk and what is blocking?",
        project=project,
        repo_data=repo_data,
        sprint_data=sprint_data,
        graph_data=graph_data,
    )
    assert "AG-101" in blocker_answer
    assert "Payment failure" in blocker_answer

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


def test_copilot_intelligence_dedup_and_merged_identities():
    project, intel = _make_sample_intelligence()
    # Duplicate SHA row is deduplicated: 4 unique commits instead of 5 raw rows
    assert intel["overview"]["total_commits"] == 4
    # Krishnaraj Singh + Krishnaraj-06 share github login krishnaraj-06 -> merged into 1 person
    all_people = intel["people"]["active_people"] + intel["people"]["earlier_people"]
    assert len(all_people) == 2
    krish = next(p for p in all_people if p.get("github_login") == "krishnaraj-06")
    assert krish["merged"] is True
    assert intel["commit_count_by_person"][krish["id"]] == 3
    # Nandraj only made a vague "New changes" commit -> NOT claimed in who_knows_what
    for area in intel["people"]["who_knows_what"]:
        names = {p["name"] for p in area["people"]}
        assert "Nandraj" not in names


def test_copilot_answers_diverse_project_questions():
    mock_db = AsyncMock()
    orchestrator = CopilotOrchestrator(mock_db)
    project, intel = _make_sample_intelligence()
    repo_data = orchestrator._build_repo_compat_dict(intel)
    sprint_data = orchestrator._build_sprint_compat_dict(intel)
    graph_data = {"neo4j_available": False, "total_nodes": 0, "total_relationships": 0, "issue_references": []}

    # 1. Exact commit SHA
    commit_ans = orchestrator._extractive_reasoning(
        user_msg="What did commit a1b2c3d change?",
        project=project,
        repo_data=repo_data,
        sprint_data=sprint_data,
        graph_data=graph_data,
        intelligence=intel,
    )
    assert "a1b2c3d" in commit_ans
    assert "backend/face_verify.py" in commit_ans

    # 2. Exact PR #3
    pr_ans = orchestrator._extractive_reasoning(
        user_msg="Tell me about PR #3",
        project=project,
        repo_data=repo_data,
        sprint_data=sprint_data,
        graph_data=graph_data,
        intelligence=intel,
    )
    assert "PR #3" in pr_ans
    assert "Add JWT auth guard" in pr_ans
    assert "MERGED" in pr_ans
    assert "backend/auth.py" in pr_ans

    # 3. Closed issue #4 (previously hidden by open-only query)
    issue_ans = orchestrator._extractive_reasoning(
        user_msg="What happened with issue #4?",
        project=project,
        repo_data=repo_data,
        sprint_data=sprint_data,
        graph_data=graph_data,
        intelligence=intel,
    )
    assert "#4" in issue_ans
    assert "JWT authentication" in issue_ans
    assert "CLOSED" in issue_ans

    # 4. Specific person lookup by alias
    person_ans = orchestrator._extractive_reasoning(
        user_msg="What did Krishnaraj-06 work on?",
        project=project,
        repo_data=repo_data,
        sprint_data=sprint_data,
        graph_data=graph_data,
        intelligence=intel,
    )
    assert "Krishnaraj Singh" in person_ans
    assert "backend/face_verify.py" in person_ans
    assert "PR #3" in person_ans

    # 5. Specific file lookup
    file_ans = orchestrator._extractive_reasoning(
        user_msg="Who modified face_verify.py?",
        project=project,
        repo_data=repo_data,
        sprint_data=sprint_data,
        graph_data=graph_data,
        intelligence=intel,
    )
    assert "backend/face_verify.py" in file_ans
    assert "2 commits" in file_ans
    assert "Krishnaraj Singh" in file_ans

    # 6. Date / Timeline & Inactive Gap question
    oct_ans = orchestrator._extractive_reasoning(
        user_msg="What happened in October 2025?",
        project=project,
        repo_data=repo_data,
        sprint_data=sprint_data,
        graph_data=graph_data,
        intelligence=intel,
    )
    assert "October 2025" in oct_ans
    assert "Face verification" in oct_ans

    # 7. GitHub Health respects real default branch ('master') and 'Unknown' protection
    health_ans = orchestrator._extractive_reasoning(
        user_msg="How is GitHub health and branch protection?",
        project=project,
        repo_data=repo_data,
        sprint_data=sprint_data,
        graph_data=graph_data,
        intelligence=intel,
    )
    assert "master" in health_ans
    assert "Unknown" in health_ans
    assert "Direct pushes" in health_ans

    # 8. Next Steps & single-contributor risks
    next_ans = orchestrator._extractive_reasoning(
        user_msg="What should we do next and are there bus factor risks?",
        project=project,
        repo_data=repo_data,
        sprint_data=sprint_data,
        graph_data=graph_data,
        intelligence=intel,
    )
    assert "Next Steps" in next_ans
    assert "Single-Contributor" in next_ans

    # 9. Graph connections for a specific contributor
    graph_ans = orchestrator._extractive_reasoning(
        user_msg="What is Krishnaraj Singh connected to in the graph?",
        project=project,
        repo_data=repo_data,
        sprint_data=sprint_data,
        graph_data=graph_data,
        intelligence=intel,
    )
    assert "Explorer Graph" in graph_ans
    assert "Direct Connections" in graph_ans

    # 10. Arbitrary technical keyword search ("JWT")
    topic_ans = orchestrator._extractive_reasoning(
        user_msg="Does this project implement JWT?",
        project=project,
        repo_data=repo_data,
        sprint_data=sprint_data,
        graph_data=graph_data,
        intelligence=intel,
    )
    assert "JWT" in topic_ans
    assert "PR #3" in topic_ans

    # 11. Follow-up coreference via conversation_history
    followup_ans = orchestrator._extractive_reasoning(
        user_msg="What files did it touch?",
        project=project,
        repo_data=repo_data,
        sprint_data=sprint_data,
        graph_data=graph_data,
        intelligence=intel,
        conversation_history=[
            ChatMessage(role="user", content="Tell me about PR #3"),
            ChatMessage(role="assistant", content="PR #3 is Add JWT auth guard."),
        ],
    )
    assert "PR #3" in followup_ans
    assert "backend/auth.py" in followup_ans

    # 12. Out-of-scope honesty (never fabricates unrecorded facts)
    honest_ans = orchestrator._extractive_reasoning(
        user_msg="What is the production AWS RDS password?",
        project=project,
        repo_data=repo_data,
        sprint_data=sprint_data,
        graph_data=graph_data,
        intelligence=intel,
    )
    assert "did not find records directly matching" in honest_ans
    assert "4 unique commits" in honest_ans


@pytest.mark.asyncio
async def test_copilot_llm_prompt_has_no_json_nameerror_and_grounds_context():
    project, intel = _make_sample_intelligence()
    mock_db = AsyncMock()
    orchestrator = CopilotOrchestrator(mock_db)
    repo_data = orchestrator._build_repo_compat_dict(intel)
    sprint_data = orchestrator._build_sprint_compat_dict(intel)
    retrieval = retrieve_query_context(intel, "Who modified face_verify.py?")

    fake_provider = MagicMock()
    fake_provider.complete = AsyncMock(
        return_value=MagicMock(content="Verified answer referencing `backend/face_verify.py`.")
    )

    with (
        patch("app.agents.copilot_orchestrator.settings.LLM_PROVIDER", "openai"),
        patch("app.agents.copilot_orchestrator.settings.OPENAI_API_KEY", "sk-real-test-key"),
        patch("app.agents.copilot_orchestrator.get_llm_provider", return_value=fake_provider),
    ):
        ans = await orchestrator._try_llm_completion(
            user_msg="Who modified face_verify.py?",
            active_project=project,
            repo_data=repo_data,
            sprint_data=sprint_data,
            graph_data={"neo4j_available": False, "total_nodes": 0, "total_relationships": 0},
            conversation_history=[],
            intelligence=intel,
            retrieval=retrieval,
        )

    assert ans is not None
    assert "face_verify.py" in ans
    fake_provider.complete.assert_awaited_once()
    sent_messages = fake_provider.complete.call_args.kwargs["messages"]
    system_content = sent_messages[0].content
    assert "targeted_query_results" in system_content
    assert "backend/face_verify.py" in system_content
    assert "github_health" in system_content


@pytest.mark.asyncio
async def test_graph_agent_scopes_worked_with_to_project_and_searches():
    mock_db = AsyncMock()
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = None
    mock_db.execute.return_value = mock_result

    queries_seen: list[tuple[str, dict]] = []

    async def _fake_run_query(cypher: str, params: dict):
        queries_seen.append((cypher, params))
        return []

    agent = GraphAgent(mock_db)
    pid = str(uuid.uuid4())
    with patch("app.agents.graph_agent.run_query", side_effect=_fake_run_query):
        await agent.get_graph_summary(pid, search_term="What touches face_verify.py?")

    worked_with_queries = [q for q, _ in queries_seen if "WORKED_WITH" in q]
    assert len(worked_with_queries) == 1
    assert "BELONGS_TO" in worked_with_queries[0]
    assert "$project_id" in worked_with_queries[0]

    cochange_queries = [q for q, _ in queries_seen if "CO_CHANGED" in q]
    assert len(cochange_queries) == 1
    assert "$project_id" in cochange_queries[0]

    # Verify search_term triggers parameterized subgraph lookup scoped to project
    assert any("terms" in p for _, p in queries_seen)


def test_copilot_focused_verbal_answers_and_proofs_no_unrequested_dump():
    """Verify real focused questions answer directly first, then show ONLY relevant proofs."""
    now = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)
    pid = uuid.uuid4()
    project = Project(
        id=pid,
        workspace_id=uuid.uuid4(),
        name="Greviances AI",
        github_repo_full_name="Krishnaraj-06/Grievances_AI",
        default_branch="main",
        synced_at=now,
    )
    c1 = Commit(
        id=uuid.uuid4(),
        project_id=pid,
        sha="e95ba71111111111111111111111111111111111",
        message="Initial commit",
        author_name="Krishnaraj-06",
        author_email="k@example.com",
        branch="main",
        committed_at=datetime(2026, 9, 2, 10, 0, 0, tzinfo=timezone.utc),
        additions=500,
        deletions=0,
        changed_files='["README.md", "backend/app/main.py", "backend/app/api/issues.py", "backend/app/api/analytics.py", "backend/Dockerfile"]',
    )
    c2 = Commit(
        id=uuid.uuid4(),
        project_id=pid,
        sha="41fea4f222222222222222222222222222222222",
        message="refactor: wire CORS_ORIGINS, validate coordinates, fix spatial=0 bug, add tests and CI",
        author_name="Krishnaraj-06",
        author_email="k@example.com",
        branch="refactor/security-tests-ci-docs",
        committed_at=datetime(2026, 12, 16, 10, 0, 0, tzinfo=timezone.utc),
        additions=120,
        deletions=20,
        changed_files='[".github/workflows/ci.yml", "backend/app/main.py", "backend/app/config.py"]',
    )
    c3 = Commit(
        id=uuid.uuid4(),
        project_id=pid,
        sha="69abb8f333333333333333333333333333333333",
        message="fix(frontend): add CSS module types, fix MapLibre background layer",
        author_name="Krishnaraj-06",
        author_email="k@example.com",
        branch="refactor/security-tests-ci-docs",
        committed_at=datetime(2026, 12, 16, 11, 0, 0, tzinfo=timezone.utc),
        additions=35,
        deletions=5,
        changed_files='["frontend/src/components/map/CivicMap.tsx", "frontend/src/types/css.d.ts"]',
    )
    pr1 = PullRequest(
        id=uuid.uuid4(),
        project_id=pid,
        number=1,
        title="refactor: harden CORS & validation, fix spatial_distance_m=0 bug, add pytest suite, CI, and architecture README",
        body="Replaces hardcoded allow_origins=['*'] with settings.CORS_ORIGINS, adds lat/lon bounds validation in ComplaintCreate, and adds pytest CI.",
        state="merged",
        author="Krishnaraj-06",
        base_branch="main",
        head_branch="refactor/security-tests-ci-docs",
        created_at=datetime(2026, 12, 16, 9, 0, 0, tzinfo=timezone.utc),
        updated_at=datetime(2026, 12, 16, 12, 0, 0, tzinfo=timezone.utc),
        merged_at=datetime(2026, 12, 16, 12, 0, 0, tzinfo=timezone.utc),
        review_count=0,
        commit_shas='["41fea4f222222222222222222222222222222222", "69abb8f333333333333333333333333333333333"]',
    )
    issue2 = Issue(
        id=uuid.uuid4(),
        project_id=pid,
        source="github",
        external_id="2",
        issue_key="#2",
        summary="security: add JWT auth for authority issue actions and upgrade Next.js 14.2.3",
        description="Authority mutation routes under backend/app/api/issues.py (confirm, reject, merge, split) do not yet verify JWT.",
        status="open",
        priority="High",
        is_closed=False,
        created_at=datetime(2026, 12, 16, 13, 0, 0, tzinfo=timezone.utc),
        updated_at=datetime(2026, 12, 16, 13, 0, 0, tzinfo=timezone.utc),
    )

    intel = assemble_project_intelligence(
        project=project,
        commits=[c1, c2, c3],
        prs=[pr1],
        issues=[issue2],
        live_github={
            "default_branch": "main",
            "branches": [{"name": "main", "protected": False}],
            "classic_protection": {"status": "forbidden", "reason": "403"},
            "branch_rules": {"status": "forbidden", "rules": []},
        },
        now=now,
    )
    orchestrator = CopilotOrchestrator(AsyncMock())
    repo_d = orchestrator._build_repo_compat_dict(intel)
    sprint_d = orchestrator._build_sprint_compat_dict(intel)
    graph_d = {"neo4j_available": False, "total_nodes": 0, "total_relationships": 0, "issue_references": []}

    # 1. "What does Greviances AI do and what stack does it use?" -> verbal architecture + stack
    arch_ans = orchestrator._extractive_reasoning(
        user_msg="What does Greviances AI do and what stack does it use?",
        project=project,
        repo_data=repo_d,
        sprint_data=sprint_d,
        graph_data=graph_d,
        intelligence=intel,
    )
    assert "Proofs from Repository" in arch_ans
    assert "MapLibre" in arch_ans
    assert "CivicMap.tsx" in arch_ans
    assert "Vague commit messages" not in arch_ans

    # 2. "Does Greviances AI verify JWT on issue actions?" -> honest "Not yet", NOT false Yes or Next Steps dump
    jwt_ans = orchestrator._extractive_reasoning(
        user_msg="Does Greviances AI verify JWT on issue actions?",
        project=project,
        repo_data=repo_d,
        sprint_data=sprint_d,
        graph_data=graph_d,
        intelligence=intel,
    )
    assert "Not yet" in jwt_ans
    assert "#2" in jwt_ans
    assert "backend/app/api/issues.py" in jwt_ans
    assert "Require pull requests" not in jwt_ans

    # 3. "Who reviewed PR #1?" -> direct verbal "Nobody reviewed PR #1" + proofs ONLY
    rev_ans = orchestrator._extractive_reasoning(
        user_msg="Who reviewed PR #1?",
        project=project,
        repo_data=repo_d,
        sprint_data=sprint_d,
        graph_data=graph_d,
        intelligence=intel,
    )
    assert "Nobody reviewed PR #1" in rev_ans
    assert "0 recorded reviews" in rev_ans
    assert "Proofs from Repository" in rev_ans
    assert "Pull Requests for" not in rev_ans

    # 4. "Who modified CivicMap.tsx?" -> direct verbal owner + commit proof ONLY (no People Overview table dump)
    cm_ans = orchestrator._extractive_reasoning(
        user_msg="Who modified CivicMap.tsx?",
        project=project,
        repo_data=repo_d,
        sprint_data=sprint_d,
        graph_data=graph_d,
        intelligence=intel,
    )
    assert "Krishnaraj-06" in cm_ans
    assert "69abb8f" in cm_ans
    assert "Who Knows What" not in cm_ans

    # 5. "Is branch protection enabled?" -> strictly answers branch protection [Unknown], NOT all 5 checks
    bp_ans = orchestrator._extractive_reasoning(
        user_msg="Is branch protection enabled?",
        project=project,
        repo_data=repo_d,
        sprint_data=sprint_d,
        graph_data=graph_d,
        intelligence=intel,
    )
    assert "Unknown" in bp_ans
    assert "Default branch protection" in bp_ans
    assert "Vague commit messages" not in bp_ans

    # 6. Structured visual payload cleanly splits verbal explanation from clickable proof cards
    ret_rev = retrieve_query_context(intel, "Who reviewed PR #1?")
    ui_rev = orchestrator._build_structured_ui_payload(
        user_msg="Who reviewed PR #1?",
        full_answer=rev_ans,
        intelligence=intel,
        retrieval=ret_rev,
        graph_data=graph_d,
    )
    assert ui_rev["verdict_tone"] == "warning"
    assert "Nobody reviewed PR #1" in ui_rev["verdict_title"]
    assert "#### Proofs from Repository" not in ui_rev["verbal_answer"]
    assert any(kf.label == "Reviews" and kf.value == "0" for kf in ui_rev["key_facts"])
    assert any(p.type == "pull_request" and p.id == "1" and "https://github.com/" in (p.url or "") for p in ui_rev["proofs"])
    pr_proof = next(p for p in ui_rev["proofs"] if p.type == "pull_request")
    assert "backend/app/main.py" in pr_proof.files

    ret_jwt = retrieve_query_context(intel, "Does Greviances AI verify JWT on issue actions?")
    ui_jwt = orchestrator._build_structured_ui_payload(
        user_msg="Does Greviances AI verify JWT on issue actions?",
        full_answer=jwt_ans,
        intelligence=intel,
        retrieval=ret_jwt,
        graph_data=graph_d,
    )
    assert ui_jwt["verdict_badge"] == "Not yet"
    assert ui_jwt["verdict_tone"] == "warning"
    assert any(p.type == "issue" and p.id == "#2" and p.status == "OPEN" for p in ui_jwt["proofs"])

    ret_bp = retrieve_query_context(intel, "Is branch protection enabled?")
    ui_bp = orchestrator._build_structured_ui_payload(
        user_msg="Is branch protection enabled?",
        full_answer=bp_ans,
        intelligence=intel,
        retrieval=ret_bp,
        graph_data=graph_d,
    )
    assert ui_bp["verdict_tone"] == "warning"
    assert any(p.type == "health_check" and p.id == "branch-protection" for p in ui_bp["proofs"])


def test_copilot_handles_casual_non_technical_and_outsider_questions():
    """Verify non-technical, outsider, and edge-case questions route cleanly without robotic fallbacks."""
    now = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)
    pid = uuid.uuid4()
    project = Project(
        id=pid,
        workspace_id=uuid.uuid4(),
        name="AttendIQ",
        github_repo_full_name="Krishnaraj-06/AttendIQ",
        default_branch="master",
        synced_at=now,
    )
    c1 = Commit(
        id=uuid.uuid4(),
        project_id=pid,
        sha="aaaa111111111111111111111111111111111111",
        message="Face Verification Implementation",
        author_name="Krishnaraj Singh",
        author_email="k@example.com",
        author_login="Krishnaraj-06",
        branch="master",
        on_default_branch=True,
        committed_at=now - timedelta(days=5),
        additions=120,
        deletions=10,
        changed_files='["server.js", "checkin.html", "student-dashboard.html", "faculty-dashboard.html"]',
    )
    c2 = Commit(
        id=uuid.uuid4(),
        project_id=pid,
        sha="bbbb222222222222222222222222222222222222",
        message="Fix QR scanner check-in and faculty export",
        author_name="Krishnaraj Singh",
        author_email="k@example.com",
        author_login="Krishnaraj-06",
        branch="master",
        on_default_branch=True,
        committed_at=now - timedelta(days=2),
        additions=40,
        deletions=8,
        changed_files='["server.js", "faculty-dashboard.html", "login.html", "package.json"]',
    )
    issue4 = Issue(
        id=uuid.uuid4(),
        project_id=pid,
        source="github",
        external_id="4",
        issue_key="#4",
        summary="security: upgrade multer to 2.x and implement server-side face matching",
        description="Needs server-side face matching verification.",
        status="open",
        priority="High",
        is_closed=False,
        created_at=now - timedelta(days=1),
        updated_at=now - timedelta(days=1),
    )

    intel = assemble_project_intelligence(
        project=project,
        commits=[c1, c2],
        prs=[],
        issues=[issue4],
        live_github={
            "default_branch": "master",
            "branches": [{"name": "master", "protected": False}],
            "classic_protection": {"status": "forbidden", "reason": "403"},
            "branch_rules": {"status": "forbidden", "rules": []},
        },
        now=now,
    )
    orchestrator = CopilotOrchestrator(AsyncMock())
    repo_d = orchestrator._build_repo_compat_dict(intel)
    sprint_d = orchestrator._build_sprint_compat_dict(intel)
    graph_d = {"neo4j_available": False, "total_nodes": 0, "total_relationships": 0, "issue_references": []}

    # 1. Previously broken sidebar prompt: "What should we work on next and why?"
    ret_next = retrieve_query_context(intel, "What should we work on next and why?")
    assert "next_steps" in ret_next["intents"]
    ans_next = orchestrator._extractive_reasoning(
        user_msg="What should we work on next and why?",
        project=project,
        repo_data=repo_d,
        sprint_data=sprint_d,
        graph_data=graph_d,
        intelligence=intel,
        retrieval=ret_next,
    )
    assert "did not find records" not in ans_next
    ui_next = orchestrator._build_structured_ui_payload(
        user_msg="What should we work on next and why?",
        full_answer=ans_next,
        intelligence=intel,
        retrieval=ret_next,
        graph_data=graph_d,
    )
    assert ui_next["verdict_badge"] == "Recommended Next"

    # 2. Outsider question (exact phrasing): "If somebody from outside asks what this project is about?"
    q_out = "If somebody from outside asks what this project is about?"
    ret_out = retrieve_query_context(intel, q_out)
    assert "architecture" in ret_out["intents"]
    ans_out = orchestrator._extractive_reasoning(
        user_msg=q_out,
        project=project,
        repo_data=repo_d,
        sprint_data=sprint_d,
        graph_data=graph_d,
        intelligence=intel,
        retrieval=ret_out,
    )
    assert "did not find records" not in ans_out
    assert "face verification" in ans_out.lower()
    assert "Node.js server" in ans_out

    # 3. Conversational health question: "How's the project health?"
    q_hlth = "How's the project health?"
    ret_hlth = retrieve_query_context(intel, q_hlth)
    assert "health" in ret_hlth["intents"]
    ans_hlth = orchestrator._extractive_reasoning(
        user_msg=q_hlth,
        project=project,
        repo_data=repo_d,
        sprint_data=sprint_d,
        graph_data=graph_d,
        intelligence=intel,
        retrieval=ret_hlth,
    )
    assert "What needs attention:" in ans_hlth
    assert "master" in ans_hlth

    # 4. Product/workspace edge case: "what if project already exists" with real duplicate list
    ws_projs = [
        {"id": str(pid), "name": "AttendIQ", "github_repo": "Krishnaraj-06/AttendIQ", "synced_at": now.isoformat()},
        {"id": str(uuid.uuid4()), "name": "AgentGraph", "github_repo": "Krishnaraj-06/AttendIQ", "synced_at": now.isoformat()},
    ]
    q_dup = "what if project already exists"
    ret_dup = retrieve_query_context(intel, q_dup)
    assert "workspace_meta" in ret_dup["intents"]
    ans_dup = orchestrator._extractive_reasoning(
        user_msg=q_dup,
        project=project,
        repo_data=repo_d,
        sprint_data=sprint_d,
        graph_data=graph_d,
        intelligence=intel,
        retrieval=ret_dup,
        workspace_projects=ws_projs,
    )
    assert "separat" in ans_dup.lower() or "separate project card" in ans_dup.lower()
    assert "Re-sync" in ans_dup
    assert "AttendIQ, AgentGraph" in ans_dup
    ui_dup = orchestrator._build_structured_ui_payload(
        user_msg=q_dup,
        full_answer=ans_dup,
        intelligence=intel,
        retrieval=ret_dup,
        graph_data=graph_d,
        workspace_projects=ws_projs,
    )
    assert ui_dup["verdict_badge"] == "Workspace Guide"
    assert any(kf.label == "Duplicate Repos" and kf.value == "1" for kf in ui_dup["key_facts"])

    # 5. Readiness / progress question: "How is it going and is it ready for demo?"
    q_vit = "How is it going and is it ready for demo?"
    ret_vit = retrieve_query_context(intel, q_vit)
    assert "vitality_readiness" in ret_vit["intents"]
    ans_vit = orchestrator._extractive_reasoning(
        user_msg=q_vit,
        project=project,
        repo_data=repo_d,
        sprint_data=sprint_d,
        graph_data=graph_d,
        intelligence=intel,
        retrieval=ret_vit,
    )
    assert "Key considerations & risks" in ans_vit
    assert "#4" in ans_vit


def test_copilot_heavy_multi_hop_and_arbitrary_rust_repo_queries():
    """Verify Copilot solves multi-hop, coupling, risk, comparison, and compound filters on any random repo."""
    now = datetime(2026, 12, 25, 12, 0, 0, tzinfo=timezone.utc)
    pid = uuid.uuid4()
    project = Project(
        id=pid,
        workspace_id=uuid.uuid4(),
        name="PulseGateway",
        description="High-throughput Rust API gateway with Redis rate limiting | Topics: rust, api-gateway, rate-limiting | Languages: Rust, SQL | README: PulseGateway routes webhooks and enforces distributed token buckets.",
        github_repo_full_name="acme-org/pulse-gateway",
        default_branch="main",
        synced_at=now,
    )
    commits = [
        Commit(
            id=uuid.uuid4(),
            project_id=pid,
            sha="c111111111111111111111111111111111111111",
            message="feat(auth): implement distributed JWT middleware Fixes #10",
            author_name="Alice Chen",
            author_email="alice@acme.io",
            author_login="alice-chen",
            branch="main",
            on_default_branch=True,
            committed_at=now - timedelta(days=12),
            additions=210,
            deletions=30,
            changed_files='["Cargo.toml", "src/auth.rs", "src/rate_limit.rs", "src/router.rs"]',
        ),
        Commit(
            id=uuid.uuid4(),
            project_id=pid,
            sha="c222222222222222222222222222222222222222",
            message="fix(auth): sync Redis token bucket with auth claims",
            author_name="Alice Chen",
            author_email="alice@acme.io",
            author_login="alice-chen",
            branch="main",
            on_default_branch=True,
            committed_at=now - timedelta(days=8),
            additions=85,
            deletions=12,
            changed_files='["src/auth.rs", "src/rate_limit.rs", "src/redis_pool.rs"]',
        ),
        Commit(
            id=uuid.uuid4(),
            project_id=pid,
            sha="c333333333333333333333333333333333333333",
            message="feat(storage): add Postgres webhook audit table",
            author_name="Bob Kumar",
            author_email="bob@acme.io",
            author_login="bob-kumar",
            branch="feat/audit",
            on_default_branch=False,
            committed_at=now - timedelta(days=4),
            additions=160,
            deletions=5,
            changed_files='["migrations/001_audit.sql", "src/router.rs", "tests/gateway_test.rs"]',
        ),
    ]
    pr7 = PullRequest(
        id=uuid.uuid4(),
        project_id=pid,
        number=7,
        title="feat: JWT verification and Redis limiter",
        body="Implements #10 end-to-end across auth and Redis limiter modules.",
        state="merged",
        author="alice-chen",
        base_branch="main",
        head_branch="feat/jwt-limiter",
        created_at=now - timedelta(days=11),
        updated_at=now - timedelta(days=10),
        merged_at=now - timedelta(days=10),
        review_count=0,
        commit_shas='["c111111111111111111111111111111111111111"]',
    )
    issue10 = Issue(
        id=uuid.uuid4(),
        project_id=pid,
        source="github",
        external_id="10",
        issue_key="#10",
        summary="Enforce JWT auth on distributed webhook gateway",
        description="Verify HMAC + JWT signatures before queuing events.",
        status="closed",
        priority="High",
        is_closed=True,
        created_at=now - timedelta(days=15),
        updated_at=now - timedelta(days=10),
    )

    intel = assemble_project_intelligence(
        project=project,
        commits=commits,
        prs=[pr7],
        issues=[issue10],
        now=now,
    )
    orch = CopilotOrchestrator(AsyncMock())
    repo_d = orch._build_repo_compat_dict(intel)
    sprint_d = orch._build_sprint_compat_dict(intel)
    graph_d = {"neo4j_available": False, "total_nodes": 0, "total_relationships": 0, "issue_references": []}

    # 1. Universal arbitrary repo detection (Rust + SQL + README description)
    ret_arch = retrieve_query_context(intel, "What does PulseGateway do and what stack does it use?")
    assert "Rust (`Cargo.toml`)" in ret_arch["stack_profile"]["stack_signals"]
    assert "api gateway" in ret_arch["stack_profile"]["capability_notes"]

    # 2. File Co-Change Coupling & Blast Radius ("What breaks if src/auth.rs changes?")
    q_coup = "What breaks if src/auth.rs changes and which files always change together?"
    ret_coup = retrieve_query_context(intel, q_coup)
    assert "coupling_blast_radius" in ret_coup["intents"]
    ans_coup = orch._extractive_reasoning(
        user_msg=q_coup, project=project, repo_data=repo_d, sprint_data=sprint_d, graph_data=graph_d, intelligence=intel, retrieval=ret_coup
    )
    assert "src/rate_limit.rs" in ans_coup
    assert "2 shared commits" in ans_coup
    ui_coup = orch._build_structured_ui_payload(
        user_msg=q_coup, full_answer=ans_coup, intelligence=intel, retrieval=ret_coup, graph_data=graph_d
    )
    assert ui_coup["verdict_badge"] == "Coupling & Impact"
    assert any(p.type == "graph_node" for p in ui_coup["proofs"])

    # 3. Subsystem / Directory Risk Audit
    q_risk = "Which directories have single owners or highest risk?"
    ret_risk = retrieve_query_context(intel, q_risk)
    assert "subsystem_risk" in ret_risk["intents"]
    ans_risk = orch._extractive_reasoning(
        user_msg=q_risk, project=project, repo_data=repo_d, sprint_data=sprint_d, graph_data=graph_d, intelligence=intel, retrieval=ret_risk
    )
    assert "migrations/" in ans_risk or "src/" in ans_risk

    # 4. Contributor Side-by-Side Comparison
    q_cmp = "Compare Alice Chen and Bob Kumar"
    ret_cmp = retrieve_query_context(intel, q_cmp)
    assert "contributor_comparison" in ret_cmp["intents"]
    ans_cmp = orch._extractive_reasoning(
        user_msg=q_cmp, project=project, repo_data=repo_d, sprint_data=sprint_d, graph_data=graph_d, intelligence=intel, retrieval=ret_cmp
    )
    assert "Alice Chen" in ans_cmp and "Bob Kumar" in ans_cmp
    assert "src/router.rs" in ans_cmp

    # 5. End-to-End Traceability Chain (#10 -> PR #7 -> Commits -> Files -> Developers)
    q_tr = "Trace issue #10 end-to-end"
    ret_tr = retrieve_query_context(intel, q_tr)
    assert "traceability_chain" in ret_tr["intents"]
    ans_tr = orch._extractive_reasoning(
        user_msg=q_tr, project=project, repo_data=repo_d, sprint_data=sprint_d, graph_data=graph_d, intelligence=intel, retrieval=ret_tr
    )
    assert "PR #7" in ans_tr
    assert "src/auth.rs" in ans_tr

    # 6. Compound Multi-Constraint Filter ("unreviewed PRs touching src")
    q_flt = "Which unreviewed PRs touched src files?"
    ret_flt = retrieve_query_context(intel, q_flt)
    assert "compound_filter" in ret_flt["intents"]
    assert ret_flt["analytical_result"]["total_matches"] == 1
    ans_flt = orch._extractive_reasoning(
        user_msg=q_flt, project=project, repo_data=repo_d, sprint_data=sprint_d, graph_data=graph_d, intelligence=intel, retrieval=ret_flt
    )
    assert "PR #7" in ans_flt

    # 7. Compound Commit Filter ("commits by Alice modified more than 2 files without an issue")
    q_cf = "Which commits by Alice modified more than 2 files without an issue?"
    ret_cf = retrieve_query_context(intel, q_cf)
    assert "compound_filter" in ret_cf["intents"]
    assert ret_cf["analytical_result"]["total_matches"] == 1
    ans_cf = orch._extractive_reasoning(
        user_msg=q_cf, project=project, repo_data=repo_d, sprint_data=sprint_d, graph_data=graph_d, intelligence=intel, retrieval=ret_cf
    )
    assert "c222222" in ans_cf
    assert "c111111" not in ans_cf


@pytest.mark.asyncio
async def test_copilot_rejects_hallucinated_llm_citations_and_blocks_trap_questions():
    project, intel = _make_sample_intelligence()
    mock_db = AsyncMock()
    orchestrator = CopilotOrchestrator(mock_db)
    repo_data = orchestrator._build_repo_compat_dict(intel)
    sprint_data = orchestrator._build_sprint_compat_dict(intel)

    # 1. Verify post-LLM claim validator rejects fabricated PR, SHA, Jira key, and file path
    hallucinated_cases = [
        "Merged in PR #999 by Krishnaraj.",
        "Commit dead9999 introduced the regression.",
        "Tracked in JIRA ticket ATT-999.",
        "Updated `backend/nonexistent_module.py` last week.",
    ]
    for bad_text in hallucinated_cases:
        ok, reasons = orchestrator._verify_llm_answer(
            user_msg="What changed recently?",
            llm_text=bad_text,
            intelligence=intel,
            retrieval=retrieve_query_context(intel, "What changed recently?"),
        )
        assert ok is False, f"Expected rejection for: {bad_text}"
        assert len(reasons) >= 1

    # 2. Verify _try_llm_completion drops hallucinated response and preserves grounded one + Coverage Note
    hallucinating_provider = MagicMock()
    hallucinating_provider.complete = AsyncMock(
        return_value=MagicMock(content="PR #999 changed `backend/fake_file.py` in commit dead9999.")
    )
    ret_file = retrieve_query_context(intel, "Who modified face_verify.py?")
    with (
        patch("app.agents.copilot_orchestrator.settings.LLM_PROVIDER", "openai"),
        patch("app.agents.copilot_orchestrator.settings.OPENAI_API_KEY", "sk-real-test-key"),
        patch("app.agents.copilot_orchestrator.get_llm_provider", return_value=hallucinating_provider),
    ):
        rejected = await orchestrator._try_llm_completion(
            user_msg="Who modified face_verify.py?",
            active_project=project,
            repo_data=repo_data,
            sprint_data=sprint_data,
            graph_data={"neo4j_available": False, "total_nodes": 0, "total_relationships": 0},
            conversation_history=[],
            intelligence=intel,
            retrieval=ret_file,
        )
    assert rejected is None

    grounded_provider = MagicMock()
    grounded_provider.complete = AsyncMock(
        return_value=MagicMock(content="Krishnaraj Singh modified `backend/face_verify.py` in PR #3.")
    )
    with (
        patch("app.agents.copilot_orchestrator.settings.LLM_PROVIDER", "openai"),
        patch("app.agents.copilot_orchestrator.settings.OPENAI_API_KEY", "sk-real-test-key"),
        patch("app.agents.copilot_orchestrator.get_llm_provider", return_value=grounded_provider),
    ):
        accepted = await orchestrator._try_llm_completion(
            user_msg="Who modified face_verify.py?",
            active_project=project,
            repo_data=repo_data,
            sprint_data=sprint_data,
            graph_data={"neo4j_available": False, "total_nodes": 0, "total_relationships": 0},
            conversation_history=[],
            intelligence=intel,
            retrieval=ret_file,
        )
    assert accepted is not None
    assert "Coverage Note" in accepted
    assert "3 of 4 commits" in accepted

    # 3. Verify trap questions (secrets & unmatched files) never invoke LLM provider
    project_res = MagicMock()
    project_res.scalars.return_value.all.return_value = [project]
    mock_db_answer = AsyncMock()
    mock_db_answer.execute.return_value = project_res
    trap_orch = CopilotOrchestrator(mock_db_answer)
    spy_provider = MagicMock()
    spy_provider.complete = AsyncMock(return_value=MagicMock(content="Leaked fake secret"))

    with (
        patch("app.agents.copilot_orchestrator.load_and_build_project_intelligence", AsyncMock(return_value=intel)),
        patch.object(GraphAgent, "get_graph_summary", AsyncMock(return_value={"neo4j_available": False, "total_nodes": 0, "total_relationships": 0})),
        patch("app.agents.copilot_orchestrator.settings.LLM_PROVIDER", "openai"),
        patch("app.agents.copilot_orchestrator.settings.OPENAI_API_KEY", "sk-real-test-key"),
        patch("app.agents.copilot_orchestrator.get_llm_provider", return_value=spy_provider),
    ):
        resp_secret = await trap_orch.answer(
            str(project.workspace_id),
            CopilotChatRequest(project_id=str(project.id), message="What is the DATABASE_PASSWORD secret in .env?"),
        )
        resp_missing_file = await trap_orch.answer(
            str(project.workspace_id),
            CopilotChatRequest(project_id=str(project.id), message="Who changed nonexistent_quantum_module.rs?"),
        )

    spy_provider.complete.assert_not_awaited()
    assert "did not find records" in resp_secret.answer or "does not store runtime secrets" in resp_secret.answer.lower()
    assert "did not find records" in resp_missing_file.answer

    # Verify a repo with generic/dynamic theme names ("Aws deployment", "Chagelog module") still refuses phantom traps
    intel_with_dynamic_themes = {
        **intel,
        "timeline": {
            **intel["timeline"],
            "themes_summary": [
                *intel["timeline"]["themes_summary"],
                {"id": "pr-99-changelog-module", "label": "Chagelog module", "commit_count": 2},
                {"id": "pr-100-aws-service", "label": "AWS production service", "commit_count": 2},
            ],
        },
    }
    ret_trap_dyn = retrieve_query_context(
        intel_with_dynamic_themes,
        "What does nonexistent_phantom_service_z99.rs do and what is the production AWS database password?",
    )
    assert ret_trap_dyn["asks_runtime_secret"] is True
    assert ret_trap_dyn["matched_themes"] == []
    assert "theme_lookup" not in ret_trap_dyn["intents"]

    ret_trap_mod = retrieve_query_context(
        intel_with_dynamic_themes,
        "Who changed nonexistent_quantum_module.rs?",
    )
    assert ret_trap_mod["unmatched_explicit_file"] is True
    assert ret_trap_mod["matched_themes"] == []
    assert "theme_lookup" not in ret_trap_mod["intents"]

    # 4. Verify "tell me about this proejct" with contributor history never hijacks into Contributor Comparison
    #    and strips HTML comments / bot trailers from PR bodies
    intel_with_trail = {
        **intel,
        "prs_catalog": [
            {
                **intel["prs_catalog"][0],
                "body": "<!-- entire-trail-link-start -->\nhttps://entire.com/gh/org/repo/-/trails/1\n<!-- entire-trail-link-end -->\n> Clean JWT middleware\n<!-- claude-projects-attribution",
            }
        ],
    }
    history_with_names = [
        ChatMessage(role="user", content="Who are the contributors?"),
        ChatMessage(role="assistant", content="Active contributors: Krishnaraj Singh, Nandraj."),
    ]
    ret_typo = retrieve_query_context(
        intel_with_trail,
        "tell me about this proejct",
        conversation_history=history_with_names,
    )
    assert "architecture" in ret_typo["intents"]
    assert ret_typo["matched_people"] == []
    assert ret_typo["analytical_result"] is None
    ans_typo = orchestrator._extractive_reasoning(
        user_msg="tell me about this proejct",
        project=project,
        repo_data=repo_data,
        sprint_data=sprint_data,
        graph_data={"neo4j_available": False, "total_nodes": 0, "total_relationships": 0},
        intelligence=intel_with_trail,
        retrieval=ret_typo,
    )
    ui_typo = orchestrator._build_structured_ui_payload(
        user_msg="tell me about this proejct",
        full_answer=ans_typo,
        intelligence=intel_with_trail,
        retrieval=ret_typo,
        graph_data={"neo4j_available": False, "total_nodes": 0, "total_relationships": 0},
    )
    assert ui_typo["verdict_badge"] == "Plain-English Brief"
    assert "<!--" not in ans_typo
    assert "entire-trail-link" not in ans_typo
    assert "server.js" not in ans_typo

    # 5. Verify project-name collision with contributor alias ("Sisyphus (Decepticon improvements)")
    #    and cybersecurity "scanner" commits never become "Contributor" or "QR attendance"
    dec_proj = Project(
        id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        name="Decepticon",
        description="Autonomous Hacking Agent for Red Team | Topics: agent, ai-penetration-testing, cybersecurity | Languages: Python, Rust, Go",
        github_repo_full_name="BitterSecurity/Decepticon",
        default_branch="main",
        synced_at=datetime(2026, 12, 28, tzinfo=timezone.utc),
    )
    dec_commits = [
        Commit(
            id=uuid.uuid4(),
            project_id=dec_proj.id,
            sha="e1" * 20,
            message="feat(recon): port unattached kg_ingest_nmap_xml scanner module",
            author_name="Sisyphus (Decepticon improvements)",
            author_email="sisyphus@decepticon.dev",
            author_login="sisyphus-dev",
            branch="main",
            committed_at=datetime(2026, 12, 27, tzinfo=timezone.utc),
            additions=120,
            deletions=8,
            changed_files='["runtime/nmap_scanner.rs"]',
        ),
    ]
    dec_intel = assemble_project_intelligence(project=dec_proj, commits=dec_commits, prs=[], issues=[])
    dec_theme_labels = [t["label"] for t in dec_intel["timeline"]["themes_summary"]]
    assert "QR attendance & check-in" not in dec_theme_labels

    q_outside = "What is Decepticon about? Explain simply for someone outside the team."
    ret_outside = retrieve_query_context(dec_intel, q_outside)
    assert "architecture" in ret_outside["intents"]
    assert ret_outside["matched_people"] == []
    assert ret_outside["unmatched_explicit_file"] is False
    ans_outside = orchestrator._extractive_reasoning(
        user_msg=q_outside,
        project=dec_proj,
        repo_data=orchestrator._build_repo_compat_dict(dec_intel),
        sprint_data=orchestrator._build_sprint_compat_dict(dec_intel),
        graph_data={"neo4j_available": False, "total_nodes": 0, "total_relationships": 0},
        intelligence=dec_intel,
        retrieval=ret_outside,
    )
    ui_outside = orchestrator._build_structured_ui_payload(
        user_msg=q_outside,
        full_answer=ans_outside,
        intelligence=dec_intel,
        retrieval=ret_outside,
        graph_data={"neo4j_available": False, "total_nodes": 0, "total_relationships": 0},
    )
    assert ui_outside["verdict_badge"] == "Plain-English Brief"
    assert "Sisyphus" not in ui_outside["verdict_title"]

    # Arbitrary free-form topic question uses stemmed topic synthesis + proofs
    q_nmap = "How does nmap scanning ingestion work?"
    ret_nmap = retrieve_query_context(dec_intel, q_nmap)
    assert "topic_search" in ret_nmap["intents"]
    assert len(ret_nmap["topic_commits"]) == 1
    ans_nmap = orchestrator._extractive_reasoning(
        user_msg=q_nmap,
        project=dec_proj,
        repo_data=orchestrator._build_repo_compat_dict(dec_intel),
        sprint_data=orchestrator._build_sprint_compat_dict(dec_intel),
        graph_data={"neo4j_available": False, "total_nodes": 0, "total_relationships": 0},
        intelligence=dec_intel,
        retrieval=ret_nmap,
    )
    assert "kg_ingest_nmap_xml" in ans_nmap or "nmap_scanner.rs" in ans_nmap

    # Verify "auth priority" does NOT hijack into next_steps ("priorities") and "open issues" does not hijack into file_lookup
    ret_prio = retrieve_query_context(intel, "What PRs fixed auth priority?")
    assert "next_steps" not in ret_prio["intents"]
    assert "topic_search" in ret_prio["intents"] or "prs_overview" in ret_prio["intents"]

    ret_iss_topic = retrieve_query_context(intel, "What open issues affect verify?")
    assert "file_lookup" not in ret_iss_topic["intents"]


@pytest.mark.asyncio
async def test_project_intelligence_cache_hits_and_invalidates():
    project, _ = _make_sample_intelligence()
    invalidate_project_intelligence_cache(project.id)

    def _scalar_list(items):
        m = MagicMock()
        m.scalars.return_value.all.return_value = items
        return m

    def _scalar_one(val=None):
        m = MagicMock()
        m.scalar_one_or_none.return_value = val
        return m

    c1 = Commit(
        id=uuid.uuid4(),
        project_id=project.id,
        sha="1" * 40,
        message="feat: initial commit",
        author_name="Alice",
        author_email="alice@example.com",
        author_login="alice",
        branch="main",
        committed_at=datetime(2026, 1, 10, tzinfo=timezone.utc),
        additions=10,
        deletions=0,
        changed_files='["app.py"]',
    )
    c2 = Commit(
        id=uuid.uuid4(),
        project_id=project.id,
        sha="2" * 40,
        message="fix: second commit",
        author_name="Alice",
        author_email="alice@example.com",
        author_login="alice",
        branch="main",
        committed_at=datetime(2026, 1, 11, tzinfo=timezone.utc),
        additions=5,
        deletions=1,
        changed_files='["app.py"]',
    )

    mock_db = AsyncMock()
    # Call 1 (1 commit) + Call 2 (same 1 commit -> cache hit) + Call 3 (2 commits -> auto state miss) + Call 4 (explicit invalidate)
    mock_db.execute.side_effect = [
        _scalar_list([c1]), _scalar_list([]), _scalar_list([]), _scalar_list([]), _scalar_list([]), _scalar_list([]), _scalar_one(None), _scalar_one(None),
        _scalar_list([c1]), _scalar_list([]), _scalar_list([]), _scalar_list([]), _scalar_list([]), _scalar_list([]), _scalar_one(None), _scalar_one(None),
        _scalar_list([c1, c2]), _scalar_list([]), _scalar_list([]), _scalar_list([]), _scalar_list([]), _scalar_list([]), _scalar_one(None), _scalar_one(None),
        _scalar_list([c1, c2]), _scalar_list([]), _scalar_list([]), _scalar_list([]), _scalar_list([]), _scalar_list([]), _scalar_one(None), _scalar_one(None),
    ]

    with patch(
        "app.agents.project_intelligence.assemble_project_intelligence",
        wraps=assemble_project_intelligence,
    ) as spy_assemble:
        res1 = await load_and_build_project_intelligence(mock_db, project, include_live_github=False)
        res2 = await load_and_build_project_intelligence(mock_db, project, include_live_github=False)
        assert res1 is res2
        assert spy_assemble.call_count == 1

        res3 = await load_and_build_project_intelligence(mock_db, project, include_live_github=False)
        assert res3["overview"]["total_commits"] == 2
        assert spy_assemble.call_count == 2

        invalidate_project_intelligence_cache(project.id)
        res4 = await load_and_build_project_intelligence(mock_db, project, include_live_github=False)
        assert res4["overview"]["total_commits"] == 2
        assert spy_assemble.call_count == 3

    invalidate_project_intelligence_cache(project.id)


def test_copilot_avoids_repo_noun_contributor_collision_and_counts_only_synced_jira_keys():
    zk_proj = Project(
        id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        name="Apache ZooKeeper",
        github_repo_full_name="apache/zookeeper",
        jira_project_key="ZOOKEEPER",
        default_branch="master",
        synced_at=datetime(2026, 12, 30, tzinfo=timezone.utc),
    )
    c1 = Commit(
        id=uuid.uuid4(),
        project_id=zk_proj.id,
        sha="a1" * 20,
        message="ZOOKEEPER-5106: Upgrade Netty for JDK-17 support",
        author_name="asf-gitbox-commits",
        author_email="commits-a@apache.org",
        author_login="asf-gitbox-commits",
        branch="master",
        committed_at=datetime(2026, 12, 28, tzinfo=timezone.utc),
        additions=10,
        deletions=2,
        changed_files='["pom.xml"]',
    )
    c2 = Commit(
        id=uuid.uuid4(),
        project_id=zk_proj.id,
        sha="b2" * 20,
        message="Clean up README notes",
        author_name="roy-commits",
        author_email="commits-r@apache.org",
        author_login="roy-commits",
        branch="master",
        committed_at=datetime(2026, 12, 29, tzinfo=timezone.utc),
        additions=4,
        deletions=1,
        changed_files='["README.md"]',
    )
    pr_jira = PullRequest(
        id=uuid.uuid4(),
        project_id=zk_proj.id,
        number=101,
        title="ZOOKEEPER-5106: Upgrade Netty",
        body="Fixes ZOOKEEPER-5106",
        state="merged",
        author="asf-gitbox-commits",
        base_branch="master",
        head_branch="ZOOKEEPER-5106",
        review_count=1,
        created_at=datetime(2026, 12, 27, tzinfo=timezone.utc),
        updated_at=datetime(2026, 12, 28, tzinfo=timezone.utc),
        merged_at=datetime(2026, 12, 28, tzinfo=timezone.utc),
    )
    pr_jdk_only = PullRequest(
        id=uuid.uuid4(),
        project_id=zk_proj.id,
        number=102,
        title="Support JDK-17 builds",
        body="No Jira key, only JDK-17 and UTF-8",
        state="merged",
        author="roy-commits",
        base_branch="master",
        head_branch="jdk17-ci",
        review_count=0,
        created_at=datetime(2026, 12, 29, tzinfo=timezone.utc),
        updated_at=datetime(2026, 12, 29, tzinfo=timezone.utc),
        merged_at=datetime(2026, 12, 29, tzinfo=timezone.utc),
    )
    ji = Issue(
        id=uuid.uuid4(),
        project_id=zk_proj.id,
        source="jira",
        external_id="135001",
        issue_key="ZOOKEEPER-5106",
        summary="Upgrade Netty",
        status="Resolved",
        sprint_name="Release 3.11.0",
        is_closed=True,
        created_at=datetime(2026, 12, 20, tzinfo=timezone.utc),
        updated_at=datetime(2026, 12, 28, tzinfo=timezone.utc),
    )

    zk_intel = assemble_project_intelligence(
        project=zk_proj, commits=[c1, c2], prs=[pr_jira, pr_jdk_only], issues=[ji]
    )
    ret_counts = retrieve_query_context(zk_intel, "How many commits, PRs, and issues are in this project?")
    assert ret_counts["matched_people"] == []
    assert ret_counts["analytical_result"] is None

    ret_trace = retrieve_query_context(zk_intel, "How does Jira connect to GitHub in this project?")
    ar = ret_trace["analytical_result"]
    assert ar is not None
    assert ar["kind"] == "jira_github_traceability"
    assert ar["jira_total"] == 1
    assert ar["prs_with_jira"] == 1


@pytest.mark.asyncio
async def test_copilot_casual_humor_track_changes_and_push_commit_draft():
    project, intel = _make_sample_intelligence()
    mock_db = AsyncMock()
    proj_res = MagicMock()
    proj_res.scalars.return_value.all.return_value = [project]
    integ_res = MagicMock()
    integ_res.scalar_one_or_none.return_value = SimpleNamespace(access_token="ghp_testtoken123", external_id="dev", is_active=True)
    mock_db.execute.side_effect = [
        proj_res,  # chat 1 project list
        proj_res,  # chat 2 project list
        proj_res,  # chat 3 project list
        integ_res,  # track_changes _get_github_token
        proj_res,  # chat 4 project list
        integ_res,  # push_commit _get_github_token
    ]

    orch = CopilotOrchestrator(mock_db)

    with (
        patch("app.agents.copilot_orchestrator.load_and_build_project_intelligence", AsyncMock(return_value=intel)),
        patch.object(GraphAgent, "get_graph_summary", AsyncMock(return_value={"neo4j_available": False, "total_nodes": 0, "total_relationships": 0})),
        patch.object(CopilotOrchestrator, "_try_llm_completion", AsyncMock(return_value=None)),
    ):
        # 1. Natural human greeting
        r_hi = await orch.answer(
            project.workspace_id,
            CopilotChatRequest(project_id=str(project.id), message="Hey bro, kaisa hai?"),
        )
        assert r_hi.verdict_badge == "Copilot Chat"
        assert "did not find" not in r_hi.answer.lower()
        assert project.name in r_hi.answer

        # 2. Grounded humor / roast
        r_roast = await orch.answer(
            project.workspace_id,
            CopilotChatRequest(project_id=str(project.id), message="Roast this repo with humor"),
        )
        assert r_roast.verdict_badge == "Repo Roast & Trivia"
        assert "roast" in r_roast.answer.lower() or "git" in r_roast.answer.lower()

        # 3. Track live changes & diff
        with patch("app.agents.copilot_orchestrator.GitHubClient") as mock_gh_cls:
            gh_inst = mock_gh_cls.return_value
            gh_inst.get_recent_commits_with_total = AsyncMock(
                return_value=[
                    {
                        "sha": "ff" * 20,
                        "html_url": "https://github.com/org/repo/commit/" + "ff" * 20,
                        "commit": {
                            "message": "feat: add live socket heartbeat",
                            "author": {"name": "Alice", "date": "2026-12-30T10:00:00Z"},
                        },
                    }
                ]
            )
            gh_inst.get_commit_detail = AsyncMock(
                return_value={
                    "sha": "ff" * 20,
                    "html_url": "https://github.com/org/repo/commit/" + "ff" * 20,
                    "commit": {
                        "message": "feat: add live socket heartbeat",
                        "author": {"name": "Alice"},
                    },
                    "files": [
                        {
                            "filename": "backend/ws.py",
                            "status": "modified",
                            "additions": 12,
                            "deletions": 2,
                            "patch": "@@ -1,2 +1,4 @@\n+ping_interval = 10",
                        }
                    ],
                }
            )
            gh_inst.close = AsyncMock()

            r_track = await orch.answer(
                project.workspace_id,
                CopilotChatRequest(project_id=str(project.id), message="Track live GitHub changes"),
            )
            assert r_track.verdict_badge == "Live Change Tracker"
            assert "backend/ws.py" in r_track.answer
            assert "ping_interval = 10" in r_track.answer

            # 4. Safe push commit draft (preview + pending_action, never writes without approval)
            gh_inst.get_file_content = AsyncMock(return_value=None)
            r_push = await orch.answer(
                project.workspace_id,
                CopilotChatRequest(
                    project_id=str(project.id),
                    message="Create docs/STATUS.md with a summary and push on a new branch with PR",
                ),
            )
            assert r_push.pending_action is not None
            assert r_push.pending_action.file_path == "docs/STATUS.md"
            assert r_push.pending_action.open_pr is True
            assert r_push.pending_action.branch.startswith("copilot/")
            assert r_push.verdict_badge == "Commit Draft Ready"
