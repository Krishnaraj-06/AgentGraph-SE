import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

from app.graph.next_steps import MAX_SUGGESTIONS, build_next_steps


def _health_payload(
    *,
    default_branch: str = "master",
    direct_pushes: str = "good",
    unreviewed_prs: str = "good",
    stale_branches: str = "good",
    branch_protection: str = "good",
    vague_commits: str = "good",
    vague_count: int = 0,
) -> dict:
    cards = [
        {
            "id": "direct-pushes",
            "title": "Direct pushes to default branch",
            "status": direct_pushes,
            "metric_summary": (
                f"10 commits of 20 pushed directly to '{default_branch}' vs. 10 commits through PRs"
                if direct_pushes == "needs_attention"
                else f"0 commits pushed directly to '{default_branch}'"
            ),
            "evidence": (
                [{"label": "Quick fix", "url": "https://github.com/o/r/commit/1"} for _ in range(6)]
                if direct_pushes == "needs_attention"
                else []
            ),
        },
        {
            "id": "unreviewed-prs",
            "title": "PRs merged without review",
            "status": unreviewed_prs,
            "metric_summary": (
                "2 merged PRs of 3 merged with 0 reviews"
                if unreviewed_prs == "needs_attention"
                else "0 merged PRs without review"
            ),
            "evidence": (
                [
                    {"label": "PR #1: Refactor", "url": "https://github.com/o/r/pull/1"},
                    {"label": "PR #2: Update", "url": "https://github.com/o/r/pull/2"},
                ]
                if unreviewed_prs == "needs_attention"
                else []
            ),
        },
        {
            "id": "stale-branches",
            "title": "Stale unmerged branches",
            "status": stale_branches,
            "metric_summary": "1 unmerged branch with no commits for 30+ days" if stale_branches == "needs_attention" else "0 stale branches",
            "evidence": (
                [{"label": "old-branch", "url": "https://github.com/o/r/tree/old-branch"}]
                if stale_branches == "needs_attention"
                else []
            ),
        },
        {
            "id": "branch-protection",
            "title": "Default branch protection",
            "status": branch_protection,
            "metric_summary": (
                f"Missing permission ('Administration: Read'): GitHub returned 403 on '{default_branch}'"
                if branch_protection == "unknown"
                else f"No classic branch protection rules found on '{default_branch}'"
            ),
            "evidence": [],
        },
        {
            "id": "vague-commits",
            "title": "Vague commit messages",
            "status": vague_commits,
            "metric_summary": f"{vague_count} commits used vague messages",
            "evidence": (
                [{"label": "New changes", "url": "https://github.com/o/r/commit/2"} for _ in range(vague_count)]
                if vague_commits == "needs_attention"
                else []
            ),
        },
    ]
    return {"default_branch": default_branch, "cards": cards}


def test_overlapping_direct_pushes_and_unreviewed_prs_merge_into_one_suggestion() -> None:
    now = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
    health = _health_payload(
        default_branch="master",
        direct_pushes="needs_attention",
        unreviewed_prs="needs_attention",
        branch_protection="unknown",
        stale_branches="needs_attention",
        vague_commits="needs_attention",
        vague_count=12,
    )
    people = {
        "who_knows_what": [
            {"theme_id": "face-verification", "label": "Face verification", "single_contributor": True},
            {"theme_id": "deployment-ci", "label": "Deployment & CI/CD", "single_contributor": True},
            {"theme_id": "backend-refactor", "label": "Backend structure & tests", "single_contributor": True},
        ],
        "uncertain_identity_matches": [
            {"primary_name": "Krishnaraj Singh", "secondary_name": "singhkrishnaraj"}
        ],
    }
    timeline = {"total_commits": 40, "missing_files_count": 0, "other_commits_count": 8}
    prs = []
    issues = [
        SimpleNamespace(
            issue_key="#4",
            summary="security: upgrade multer to 2.x",
            description="",
            is_closed=False,
            url="https://github.com/o/r/issues/4",
        )
    ]

    res = build_next_steps(
        project_id=str(uuid.uuid4()),
        project_name="AttendIQ",
        github_repo="Krishnaraj-06/AttendIQ",
        project_synced_at=now,
        health=health,
        people=people,
        timeline=timeline,
        prs=prs,
        issues=issues,
        now=now,
    )

    ids = [s["id"] for s in res["suggestions"]]
    assert len(res["suggestions"]) <= MAX_SUGGESTIONS
    # Direct pushes + unreviewed PRs merged into one single rule
    assert ids.count("pr-review-gate") == 1
    pr_gate = res["suggestions"][0]
    assert pr_gate["priority"] == "High"
    assert "'master'" in pr_gate["action"]
    assert "Direct pushes" in pr_gate["sources"]
    assert "Unreviewed PRs" in pr_gate["sources"]
    # Unknown branch protection suggests getting access, without claiming a problem
    access_item = next(s for s in res["suggestions"] if s["id"] == "unlock-unknown-access")
    assert "Administration: Read" in access_item["action"]


def test_fewer_than_five_shown_when_evidence_weak_or_clean() -> None:
    now = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
    clean_health = _health_payload(vague_commits="needs_attention", vague_count=1)  # 1/50 = 2% (< 15% weak evidence)
    res = build_next_steps(
        project_id=str(uuid.uuid4()),
        project_name="CleanRepo",
        github_repo="o/clean",
        project_synced_at=now,
        health=clean_health,
        people={"who_knows_what": [{"theme_id": "api", "label": "API", "single_contributor": False}], "uncertain_identity_matches": []},
        timeline={"total_commits": 50, "missing_files_count": 0, "other_commits_count": 0},
        prs=[],
        issues=[],
        now=now,
    )
    assert res["suggestions"] == []


def test_done_dismiss_undo_and_recheck_after_next_sync() -> None:
    old_sync = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    newer_sync = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    health = _health_payload(direct_pushes="needs_attention", branch_protection="good")
    people = {"who_knows_what": [], "uncertain_identity_matches": []}
    timeline = {"total_commits": 20, "missing_files_count": 0, "other_commits_count": 0}

    # Same sync -> marked done, not yet verified, needs_recheck False
    done_same_sync = build_next_steps(
        project_id=str(uuid.uuid4()),
        project_name="Repo",
        github_repo="o/r",
        project_synced_at=old_sync,
        health=health,
        people=people,
        timeline=timeline,
        prs=[],
        issues=[],
        decisions=[
            SimpleNamespace(
                suggestion_id="pr-review-gate",
                status="done",
                synced_at_snapshot=old_sync,
            )
        ],
        now=newer_sync,
    )
    s1 = done_same_sync["suggestions"][0]
    assert s1["user_status"] == "done"
    assert s1["needs_recheck"] is False
    assert "Will be rechecked after the next repository sync" in s1["verification_note"]

    # After newer sync where problem persists -> needs_recheck True
    done_after_sync = build_next_steps(
        project_id=str(uuid.uuid4()),
        project_name="Repo",
        github_repo="o/r",
        project_synced_at=newer_sync,
        health=health,
        people=people,
        timeline=timeline,
        prs=[],
        issues=[],
        decisions=[
            SimpleNamespace(
                suggestion_id="pr-review-gate",
                status="done",
                synced_at_snapshot=old_sync,
            )
        ],
        now=newer_sync,
    )
    s2 = done_after_sync["suggestions"][0]
    assert s2["user_status"] == "done"
    assert s2["needs_recheck"] is True
    assert "Still detected after a newer repository sync" in s2["verification_note"]
