import json
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

from app.graph.health import build_github_health


def _commit(
    sha: str,
    committed_at: datetime,
    message: str,
    *,
    author_name: str = "Developer",
    author_email: str = "dev@example.com",
    on_default_branch: bool | None = True,
) -> SimpleNamespace:
    return SimpleNamespace(
        sha=sha,
        message=message,
        committed_at=committed_at,
        author_name=author_name,
        author_email=author_email,
        on_default_branch=on_default_branch,
    )


def _pr(
    number: int,
    title: str,
    *,
    state: str = "merged",
    review_count: int | None = 1,
    merge_commit_sha: str | None = None,
    commit_shas: list[str] | None = None,
    created_at: datetime | None = None,
    merged_at: datetime | None = None,
) -> SimpleNamespace:
    ts = created_at or datetime(2026, 12, 10, tzinfo=timezone.utc)
    return SimpleNamespace(
        number=number,
        title=title,
        state=state,
        review_count=review_count,
        merge_commit_sha=merge_commit_sha,
        commit_shas=json.dumps(commit_shas) if commit_shas is not None else None,
        created_at=ts,
        updated_at=ts,
        merged_at=merged_at or (ts if state == "merged" else None),
    )


def test_direct_pushes_does_not_count_squash_or_rebase_merges() -> None:
    now = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
    squash_sha = "1" * 40
    rebase_sha = "2" * 40
    direct_sha = "3" * 40

    commits = [
        _commit(squash_sha, datetime(2026, 12, 12, tzinfo=timezone.utc), "feat: add auth (#1)"),
        _commit(
            rebase_sha,
            datetime(2026, 12, 14, tzinfo=timezone.utc),
            "Add health check endpoint",
            author_email="alice@example.com",
        ),
        _commit(direct_sha, datetime(2026, 12, 16, tzinfo=timezone.utc), "Quick hotfix directly on main"),
    ]
    prs = [
        # Squash-merged PR: merge_commit_sha matches squash_sha, while pre-squash branch SHA differs
        _pr(
            1,
            "feat: add auth",
            merge_commit_sha=squash_sha,
            commit_shas=["9" * 40],
            review_count=1,
        ),
        # Rebase-merged PR: rebased SHA on main differs from pre-rebase SHA, signature matches
        _pr(
            2,
            "Add health check endpoint",
            merge_commit_sha="8" * 40,
            commit_shas=["7" * 40],
            review_count=1,
        ),
    ]

    live_github = {
        "default_branch": "main",
        "default_branch_shas": {squash_sha, rebase_sha, direct_sha},
        "pr_details": {
            1: {"merge_commit_sha": squash_sha, "commit_shas": ["9" * 40], "commit_signatures": [], "review_count": 1},
            2: {
                "merge_commit_sha": "8" * 40,
                "commit_shas": ["7" * 40],
                "commit_signatures": [("add health check endpoint", "alice@example.com")],
                "review_count": 1,
            },
        },
        "branches": [{"name": "main", "protected": True}],
        "classic_protection": {"status": "protected", "data": {"required_pull_request_reviews": {"required_approving_review_count": 1}}},
        "branch_rules": {"status": "ok", "rules": []},
    }

    res = build_github_health(
        project_id=str(uuid.uuid4()),
        project_name="Demo",
        github_repo="owner/demo",
        default_branch="main",
        commits=commits,
        prs=prs,
        live_github=live_github,
        now=now,
    )

    cards_by_id = {c["id"]: c for c in res["cards"]}
    direct_card = cards_by_id["direct-pushes"]
    assert direct_card["status"] == "needs_attention"
    assert "1 commit of 3 pushed directly to 'main' vs. 2 commits through PRs" in direct_card["metric_summary"]
    assert len(direct_card["evidence"]) == 1
    assert direct_card["evidence"][0]["label"] == "Quick hotfix directly on main"
    # Cards needing attention come first
    assert res["cards"][0]["status"] == "needs_attention"


def test_missing_permissions_returns_unknown_and_not_good_or_bad() -> None:
    now = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
    res = build_github_health(
        project_id=str(uuid.uuid4()),
        project_name="AttendIQ",
        github_repo="Krishnaraj-06/AttendIQ",
        default_branch="master",
        commits=[
            _commit("a" * 40, datetime(2026, 12, 16, tzinfo=timezone.utc), "Add clear login validation")
        ],
        prs=[],  # 0 merged PRs -> unreviewed PR check must be Unknown
        live_github={
            "default_branch": "master",
            "branches": None,  # missing token / API unavailable -> stale branches Unknown
            "classic_protection": {"status": "forbidden", "detail": "Resource not accessible by PAT"},
            "branch_rules": {"status": "ok", "rules": []},
        },
        now=now,
    )

    by_id = {c["id"]: c for c in res["cards"]}
    assert by_id["branch-protection"]["status"] == "unknown"
    assert "403" in by_id["branch-protection"]["metric_summary"]
    assert by_id["stale-branches"]["status"] == "unknown"
    assert by_id["unreviewed-prs"]["status"] == "unknown"
    assert by_id["vague-commits"]["status"] == "good"
    # No overall numeric score in payload
    assert "score" not in res


def test_stale_branches_unreviewed_prs_protection_and_vague_commits() -> None:
    now = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
    c_vague = _commit("b" * 40, datetime(2026, 12, 15, tzinfo=timezone.utc), "New changes")
    c_good = _commit("c" * 40, datetime(2026, 12, 16, tzinfo=timezone.utc), "Add server rate limiter")
    pr_unreviewed = _pr(3, "Refactor auth middleware", state="merged", review_count=0, commit_shas=["b" * 40, "c" * 40])

    live_github = {
        "default_branch": "main",
        "default_branch_shas": {"b" * 40, "c" * 40},
        "pr_details": {
            3: {"merge_commit_sha": None, "commit_shas": ["b" * 40, "c" * 40], "commit_signatures": [], "review_count": 0},
        },
        "branches": [
            {"name": "main", "protected": False, "ahead_by": 0, "last_commit_at": "2026-12-16T12:00:00Z"},
            # Old unmerged branch (>= 30 days) -> stale!
            {"name": "old-feature", "protected": False, "ahead_by": 2, "last_commit_at": "2026-10-01T12:00:00Z", "url": "https://github.com/o/r/tree/old-feature"},
            # Old already-merged branch (ahead_by == 0) -> NOT stale!
            {"name": "merged-branch", "protected": False, "ahead_by": 0, "last_commit_at": "2026-09-01T12:00:00Z", "url": "https://github.com/o/r/tree/merged-branch"},
        ],
        "classic_protection": {"status": "unprotected"},
        "branch_rules": {"status": "ok", "rules": []},
    }

    res = build_github_health(
        project_id=str(uuid.uuid4()),
        project_name="Repo",
        github_repo="o/r",
        default_branch="main",
        commits=[c_vague, c_good],
        prs=[pr_unreviewed],
        live_github=live_github,
        now=now,
    )

    by_id = {c["id"]: c for c in res["cards"]}
    assert by_id["direct-pushes"]["status"] == "good"
    assert by_id["unreviewed-prs"]["status"] == "needs_attention"
    assert "1 merged PR of 1 merged with 0 reviews" in by_id["unreviewed-prs"]["metric_summary"]

    assert by_id["stale-branches"]["status"] == "needs_attention"
    assert len(by_id["stale-branches"]["evidence"]) == 1
    assert by_id["stale-branches"]["evidence"][0]["label"] == "old-feature"

    assert by_id["branch-protection"]["status"] == "needs_attention"
    assert by_id["vague-commits"]["status"] == "needs_attention"
    assert by_id["vague-commits"]["evidence"][0]["label"] == "New changes"

    # Needs attention cards must all precede good cards
    statuses = [c["status"] for c in res["cards"]]
    assert statuses == ["needs_attention", "needs_attention", "needs_attention", "needs_attention", "good"]


def test_evidence_keeps_all_items_and_uses_real_default_branch_name() -> None:
    now = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
    commits = [
        _commit(f"{i:040x}", datetime(2026, 12, (i % 20) + 1, tzinfo=timezone.utc), f"Direct change {i}")
        for i in range(22)
    ]
    res = build_github_health(
        project_id=str(uuid.uuid4()),
        project_name="AttendIQ",
        github_repo="Krishnaraj-06/AttendIQ",
        default_branch="master",
        commits=commits,
        prs=[],
        live_github={
            "default_branch": "master",
            "default_branch_shas": {c.sha for c in commits},
            "classic_protection": {"status": "forbidden"},
            "branch_rules": {"status": "ok", "rules": []},
        },
        now=now,
    )

    by_id = {c["id"]: c for c in res["cards"]}
    assert len(by_id["direct-pushes"]["evidence"]) == 22
    assert "'master'" in by_id["unreviewed-prs"]["why_it_matters"]
    assert "main" not in by_id["unreviewed-prs"]["why_it_matters"].lower()
    assert "Administration: Read" in by_id["branch-protection"]["metric_summary"]
    assert "Workspace Settings" in by_id["branch-protection"]["suggested_fix"]


async def test_live_github_health_probe_uses_ttl_cache_to_avoid_repeat_github_calls(monkeypatch) -> None:
    from unittest.mock import AsyncMock
    from app.api.v1.endpoints import graph as graph_ep

    graph_ep._LIVE_GITHUB_HEALTH_CACHE.clear()
    calls = {"repo": 0}

    class FakeGitHubClient:
        rate_limit_remaining = 5000

        def __init__(self, token: str) -> None:
            self.token = token

        async def get_repo(self, repo_name: str) -> dict:
            calls["repo"] += 1
            return {"default_branch": "master"}

        async def get_commits(self, repo_name: str, branch: str | None = None) -> list:
            return []

        async def get_pull_requests(self, repo_name: str, state: str = "all") -> list:
            return []

        async def get_branches(self, repo_name: str) -> list:
            return []

        async def get_branch_protection_status(self, repo_name: str, branch: str) -> dict:
            return {"status": "forbidden"}

        async def get_branch_rules_status(self, repo_name: str, branch: str) -> dict:
            return {"status": "ok", "rules": []}

        async def close(self) -> None:
            return None

    monkeypatch.setattr(graph_ep, "GitHubClient", FakeGitHubClient)

    proj = SimpleNamespace(
        id=uuid.uuid4(),
        github_repo_full_name="Krishnaraj-06/AttendIQ",
        default_branch="master",
        synced_at=datetime(2026, 12, 24, tzinfo=timezone.utc),
    )
    integ = SimpleNamespace(
        access_token="ghp_test",
        synced_at=datetime(2026, 12, 24, tzinfo=timezone.utc),
    )
    fake_db = SimpleNamespace(
        execute=AsyncMock(
            return_value=SimpleNamespace(scalar_one_or_none=lambda: integ)
        ),
        flush=AsyncMock(),
    )

    first = await graph_ep._collect_live_github_health_data(fake_db, proj, uuid.uuid4(), [], [])
    second = await graph_ep._collect_live_github_health_data(fake_db, proj, uuid.uuid4(), [], [])

    assert first["default_branch"] == "master"
    assert second["classic_protection"]["status"] == "forbidden"
    assert calls["repo"] == 1
    graph_ep._LIVE_GITHUB_HEALTH_CACHE.clear()
