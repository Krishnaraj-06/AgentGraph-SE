from datetime import datetime, timezone
from types import SimpleNamespace

from app.graph.insights import (
    build_commit_timeline,
    build_overview_summary,
    pluralize,
    resolve_contributor_identities,
)


def _make_commit(
    committed_at: datetime,
    author_name: str = "Alice",
    author_email: str | None = "alice@example.com",
    author_login: str | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        committed_at=committed_at,
        author_name=author_name,
        author_email=author_email,
        author_login=author_login,
    )


def _make_pr(
    author: str,
    state: str = "merged",
    created_at: datetime | None = None,
    updated_at: datetime | None = None,
    merged_at: datetime | None = None,
) -> SimpleNamespace:
    ts = created_at or datetime(2026, 3, 1, tzinfo=timezone.utc)
    return SimpleNamespace(
        author=author,
        state=state,
        created_at=ts,
        updated_at=updated_at or ts,
        merged_at=merged_at,
    )


def test_build_commit_timeline_includes_empty_weeks_and_year_boundaries() -> None:
    commits = [
        _make_commit(datetime(2025, 12, 23, 10, 0, tzinfo=timezone.utc)),  # week of Dec 22, 2025
        _make_commit(datetime(2025, 12, 30, 15, 0, tzinfo=timezone.utc)),  # week of Dec 29, 2025
        _make_commit(datetime(2026, 1, 14, 9, 0, tzinfo=timezone.utc)),    # week of Jan 12, 2026
    ]
    now = datetime(2026, 1, 16, 12, 0, tzinfo=timezone.utc)

    timeline = build_commit_timeline(commits, now=now)

    assert timeline["granularity"] == "week"
    buckets = timeline["buckets"]
    # Weeks: Dec 22, Dec 29, Jan 5 (empty), Jan 12
    assert [b["period_start"] for b in buckets] == [
        "2025-12-22",
        "2025-12-29",
        "2026-01-05",
        "2026-01-12",
    ]
    assert [b["commits"] for b in buckets] == [1, 1, 0, 1]
    assert buckets[0]["year"] == 2025
    assert buckets[1]["label"] == "Dec 29, 2025"
    assert buckets[2]["label"] == "Jan 05, 2026"
    assert buckets[2]["year"] == 2026


def test_build_commit_timeline_switches_to_monthly_bars_for_long_ranges() -> None:
    commits = [
        _make_commit(datetime(2025, 11, 5, 12, 0, tzinfo=timezone.utc)),
        _make_commit(datetime(2025, 11, 20, 12, 0, tzinfo=timezone.utc)),
        _make_commit(datetime(2026, 4, 2, 12, 0, tzinfo=timezone.utc)),
    ]
    now = datetime(2026, 4, 10, 12, 0, tzinfo=timezone.utc)

    timeline = build_commit_timeline(commits, now=now)

    assert timeline["granularity"] == "month"
    assert timeline["total_weeks"] > 16
    buckets = timeline["buckets"]
    assert [b["period_start"] for b in buckets] == [
        "2025-11-01",
        "2025-12-01",
        "2026-01-01",
        "2026-02-01",
        "2026-03-01",
        "2026-04-01",
    ]
    assert [b["label"] for b in buckets] == [
        "Nov 2025",
        "Dec 2025",
        "Jan 2026",
        "Feb 2026",
        "Mar 2026",
        "Apr 2026",
    ]
    assert [b["commits"] for b in buckets] == [2, 0, 0, 0, 0, 1]


def test_resolve_identities_merges_by_login_and_noreply_and_splits_30d_window() -> None:
    now = datetime(2026, 4, 15, 12, 0, tzinfo=timezone.utc)
    commits = [
        # Recent contributor with full name + explicit GitHub login + noreply email variant
        _make_commit(
            datetime(2026, 4, 10, tzinfo=timezone.utc),
            author_name="Nandraj Singh",
            author_email="nandraj@personal.dev",
            author_login="nandrajsingh05",
        ),
        _make_commit(
            datetime(2026, 4, 12, tzinfo=timezone.utc),
            author_name="nandrajsingh05",
            author_email="98765+nandrajsingh05@users.noreply.github.com",
            author_login=None,
        ),
        # Older contributor (> 30 days ago)
        _make_commit(
            datetime(2026, 1, 5, tzinfo=timezone.utc),
            author_name="Simmi Singh",
            author_email="simmi@example.com",
            author_login="simmisingh24jan",
        ),
    ]
    prs = [
        _make_pr(
            author="nandrajsingh05",
            state="merged",
            created_at=datetime(2026, 4, 11, tzinfo=timezone.utc),
            merged_at=datetime(2026, 4, 11, tzinfo=timezone.utc),
        )
    ]

    result = resolve_contributor_identities(commits, prs, now=now)

    assert result["all_time_count"] == 2
    assert result["merged_count"] == 1
    assert len(result["active_contributors_30d"]) == 1
    active = result["active_contributors_30d"][0]
    assert active["name"] == "Nandraj Singh"
    assert active["github_login"] == "nandrajsingh05"
    assert active["merged"] is True
    assert "nandrajsingh05" in active["aliases"]
    assert [c["name"] for c in result["all_contributors"]] == [
        "Nandraj Singh",
        "Simmi Singh",
    ]


def test_resolve_identities_flags_uncertain_matches_and_respects_resolution() -> None:
    now = datetime(2026, 4, 15, 12, 0, tzinfo=timezone.utc)
    commits = [
        _make_commit(
            datetime(2026, 4, 10, tzinfo=timezone.utc),
            author_name="Krishnaraj Singh",
            author_email="krishna@gmail.com",
            author_login=None,
        ),
        _make_commit(
            datetime(2026, 4, 12, tzinfo=timezone.utc),
            author_name="Krishnaraj-06",
            author_email="krishnaraj06@outlook.com",
            author_login="Krishnaraj-06",
        ),
    ]

    unresolved = resolve_contributor_identities(commits, [], now=now)
    assert unresolved["all_time_count"] == 2
    assert len(unresolved["uncertain_matches"]) == 1
    match = unresolved["uncertain_matches"][0]
    assert {match["primary_name"], match["secondary_name"]} == {
        "Krishnaraj Singh",
        "Krishnaraj-06",
    }

    confirmed = resolve_contributor_identities(
        commits,
        [],
        matches=[
            SimpleNamespace(
                source_key=match["source_key"],
                target_key=match["target_key"],
                status="confirmed",
            )
        ],
        now=now,
    )
    assert confirmed["all_time_count"] == 1
    assert confirmed["merged_count"] == 1
    assert confirmed["uncertain_matches"] == []
    assert confirmed["all_contributors"][0]["name"] == "Krishnaraj Singh"
    assert confirmed["all_contributors"][0]["github_login"] == "krishnaraj-06"

    dismissed = resolve_contributor_identities(
        commits,
        [],
        matches=[
            SimpleNamespace(
                source_key=match["source_key"],
                target_key=match["target_key"],
                status="dismissed",
            )
        ],
        now=now,
    )
    assert dismissed["all_time_count"] == 2
    assert dismissed["uncertain_matches"] == []


def test_overview_summary_compares_recent_activity_and_reports_inactive_gap() -> None:
    now = datetime(2026, 4, 15, 12, 0, tzinfo=timezone.utc)
    # cutoff_30d is Mar 16, cutoff_60d is Feb 14: 1 commit in last 30d vs 2 commits in prior 30d
    commits = [
        _make_commit(datetime(2026, 1, 1, tzinfo=timezone.utc)),
        _make_commit(datetime(2026, 2, 10, tzinfo=timezone.utc)),  # 40d quiet gap from Jan 1
        _make_commit(datetime(2026, 3, 2, tzinfo=timezone.utc)),   # prior 30d
        _make_commit(datetime(2026, 3, 8, tzinfo=timezone.utc)),   # prior 30d
        _make_commit(datetime(2026, 4, 10, tzinfo=timezone.utc)),  # last 30d
    ]
    prs = [_make_pr("alice", state="open", created_at=datetime(2026, 4, 11, tzinfo=timezone.utc))]

    summary = build_overview_summary(
        project_name="AgentGraph",
        commits=commits,
        prs=prs,
        issues=[],
        active_30d_count=1,
        all_time_contributors_count=1,
        last_activity_at=datetime(2026, 4, 11, tzinfo=timezone.utc),
        now=now,
    )

    assert summary["recent_commits_30d"] == 1
    assert summary["previous_commits_30d"] == 2
    assert "In the last 30 days, AgentGraph recorded 1 commit" in summary["summary"]
    assert "down from 2 commits in the prior 30 days" in summary["summary"]
    assert "across 1 active contributor." in summary["summary"]
    assert "quiet gap" in summary["summary"]
    assert "Pull requests: 1 open." in summary["summary"]
    assert pluralize(1, "commit") == "1 commit"
    assert pluralize(2, "commit") == "2 commits"


def test_overview_summary_handles_inactive_recent_window_and_empty_repo() -> None:
    now = datetime(2026, 4, 15, 12, 0, tzinfo=timezone.utc)
    older_commits = [
        _make_commit(datetime(2026, 1, 10, tzinfo=timezone.utc)),
        _make_commit(datetime(2026, 1, 20, tzinfo=timezone.utc)),
    ]

    inactive = build_overview_summary(
        project_name="Newsify",
        commits=older_commits,
        prs=[],
        issues=[],
        active_30d_count=0,
        all_time_contributors_count=1,
        last_activity_at=datetime(2026, 1, 20, tzinfo=timezone.utc),
        now=now,
    )
    assert inactive["recent_commits_30d"] == 0
    assert "No activity in the last 85 days (12 weeks) for Newsify." in inactive["summary"]
    assert "Earlier periods recorded 2 commits across 1 contributor." in inactive["summary"]

    empty = build_overview_summary(
        project_name="EmptyRepo",
        commits=[],
        prs=[],
        issues=[],
        active_30d_count=0,
        all_time_contributors_count=0,
        last_activity_at=None,
        now=now,
    )
    assert "No repository activity has been synced for EmptyRepo yet." in empty["summary"]
