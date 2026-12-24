import json
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

from app.graph.insights import resolve_contributor_identities
from app.graph.people import build_project_people


def _commit(
    sha: str,
    committed_at: datetime,
    message: str,
    *,
    author_name: str,
    author_email: str,
    author_login: str | None = None,
    changed_files: list[str] | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        sha=sha,
        message=message,
        committed_at=committed_at,
        author_name=author_name,
        author_email=author_email,
        author_login=author_login,
        changed_files=json.dumps(changed_files) if changed_files is not None else None,
    )


def _pr(
    number: int,
    title: str,
    *,
    author: str,
    state: str = "merged",
    created_at: datetime | None = None,
    commit_shas: list[str] | None = None,
) -> SimpleNamespace:
    ts = created_at or datetime(2026, 12, 16, tzinfo=timezone.utc)
    return SimpleNamespace(
        number=number,
        title=title,
        body="",
        state=state,
        author=author,
        base_branch="main",
        head_branch="feature",
        created_at=ts,
        updated_at=ts,
        merged_at=ts if state == "merged" else None,
        commit_shas=json.dumps(commit_shas) if commit_shas is not None else None,
    )


def _issue(
    issue_key: str,
    summary: str,
    *,
    assignee: str | None = None,
    reporter: str | None = None,
    status: str = "open",
    is_closed: bool = False,
) -> SimpleNamespace:
    return SimpleNamespace(
        issue_key=issue_key,
        summary=summary,
        assignee=assignee,
        reporter=reporter,
        status=status,
        is_closed=is_closed,
        url=f"https://github.com/owner/repo/issues/{issue_key.lstrip('#')}",
    )


def test_identity_merging_uses_github_logins_and_flags_similar_names_without_automerging() -> None:
    now = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
    commits = [
        _commit(
            "1" * 40,
            datetime(2026, 12, 16, tzinfo=timezone.utc),
            "Implement face verification page",
            author_name="Krishnaraj Singh",
            author_email="krishna@personal.dev",
            author_login="Krishnaraj-06",
            changed_files=["face-verification.html"],
        ),
        _commit(
            "2" * 40,
            datetime(2026, 12, 15, tzinfo=timezone.utc),
            "Update README",
            author_name="Krishnaraj-06",
            author_email="165877909+Krishnaraj-06@users.noreply.github.com",
            author_login=None,  # merges via noreply login == krishnaraj-06
            changed_files=["README.md"],
        ),
        # Older local commit without GitHub login metadata, only similar name -> must NOT auto-merge
        _commit(
            "3" * 40,
            datetime(2026, 9, 28, tzinfo=timezone.utc),
            "Add live attendance QR timer",
            author_name="singhkrishnaraj",
            author_email="48071338-singhkrishnaraj@users.noreply.replit.com",
            author_login=None,
            changed_files=["checkin.html", "js/qrcode.js"],
        ),
    ]

    res = resolve_contributor_identities(commits, [], now=now)
    assert res["all_time_count"] == 2
    assert len(res["uncertain_matches"]) == 1
    match = res["uncertain_matches"][0]
    assert {match["primary_name"], match["secondary_name"]} == {
        "Krishnaraj Singh",
        "singhkrishnaraj",
    }

    # Confirming the uncertain match merges themes & commits into one person cleanly
    confirmed = build_project_people(
        project_id=str(uuid.uuid4()),
        project_name="AttendIQ",
        github_repo="Krishnaraj-06/AttendIQ",
        commits=commits,
        prs=[],
        issues=[],
        identity_matches=[
            SimpleNamespace(
                source_key=match["source_key"],
                target_key=match["target_key"],
                status="confirmed",
            )
        ],
        now=now,
    )
    assert len(confirmed["active_people"]) == 1
    assert confirmed["earlier_people"] == []
    assert confirmed["uncertain_identity_matches"] == []
    assert len(confirmed["resolved_identity_matches"]) == 1
    assert confirmed["resolved_identity_matches"][0]["status"] == "confirmed"

    # Undoing (empty identity_matches) restores the separate profiles & uncertain match prompt
    undone = build_project_people(
        project_id=str(uuid.uuid4()),
        project_name="AttendIQ",
        github_repo="Krishnaraj-06/AttendIQ",
        commits=commits,
        prs=[],
        issues=[],
        identity_matches=[],
        now=now,
    )
    assert len(undone["active_people"]) == 1
    assert len(undone["earlier_people"]) == 1
    assert len(undone["uncertain_identity_matches"]) == 1
    assert undone["resolved_identity_matches"] == []
    person = confirmed["active_people"][0]
    assert person["name"] == "Krishnaraj Singh"
    assert person["github_login"] == "krishnaraj-06"
    assert {t["theme_id"] for t in person["themes"]} == {
        "face-verification",
        "documentation",
        "qr-checkin",
    }


def test_people_sorted_by_recency_split_30d_and_exclude_other_from_expertise() -> None:
    now = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
    commits = [
        # Active user: fewer commits (1), most recent (Dec 20)
        _commit(
            "a" * 40,
            datetime(2026, 12, 20, tzinfo=timezone.utc),
            "Add face verification check",
            author_name="Alice",
            author_email="alice@example.com",
            author_login="alice-dev",
            changed_files=["face-verification.html"],
        ),
        # Active user #2: 2 commits, slightly older (Dec 10)
        _commit(
            "b" * 40,
            datetime(2026, 12, 10, tzinfo=timezone.utc),
            "Add face registration UI",
            author_name="Bob",
            author_email="bob@example.com",
            author_login="bob-dev",
            changed_files=["face-registration.html"],
        ),
        # Unclassified commit by Bob must NOT claim expertise in People or Who Knows What
        _commit(
            "c" * 40,
            datetime(2026, 12, 11, tzinfo=timezone.utc),
            "New changes",
            author_name="Bob",
            author_email="bob@example.com",
            author_login="bob-dev",
            changed_files=None,
        ),
        # Earlier contributor (> 30 days ago) with 3 commits (must still be in earlier_people, NOT ranked higher)
        _commit(
            "d" * 40,
            datetime(2026, 10, 5, tzinfo=timezone.utc),
            "Add Dockerfile for deployment",
            author_name="Charlie",
            author_email="charlie@example.com",
            author_login="charlie-dev",
            changed_files=["Dockerfile"],
        ),
        _commit(
            "e" * 40,
            datetime(2026, 10, 4, tzinfo=timezone.utc),
            "Configure render deployment",
            author_name="Charlie",
            author_email="charlie@example.com",
            author_login="charlie-dev",
            changed_files=["render.yaml"],
        ),
        _commit(
            "f" * 40,
            datetime(2026, 10, 3, tzinfo=timezone.utc),
            "Add Procfile",
            author_name="Charlie",
            author_email="charlie@example.com",
            author_login="charlie-dev",
            changed_files=["Procfile"],
        ),
    ]
    prs = [
        _pr(
            4,
            "Deploy setup",
            author="charlie-dev",
            state="merged",
            created_at=datetime(2026, 10, 5, tzinfo=timezone.utc),
            commit_shas=["d" * 40],
        )
    ]
    issues = [
        _issue("#7", "Harden face verification thresholds", assignee="alice-dev", reporter="bob-dev")
    ]

    result = build_project_people(
        project_id=str(uuid.uuid4()),
        project_name="AttendIQ",
        github_repo="Krishnaraj-06/AttendIQ",
        commits=commits,
        prs=prs,
        issues=issues,
        now=now,
    )

    # Sorted by most recently active (Bob Dec 11 > Alice Dec 20? Wait: Alice Dec 20 > Bob Dec 11)
    assert [p["name"] for p in result["active_people"]] == ["Alice", "Bob"]
    assert [p["name"] for p in result["earlier_people"]] == ["Charlie"]

    # No commit count rankings/scores attached to person cards
    alice = result["active_people"][0]
    bob = result["active_people"][1]
    charlie = result["earlier_people"][0]
    assert "commit_count" not in alice
    assert alice["github_url"] == "https://github.com/alice-dev"
    assert alice["issues"][0]["issue_key"] == "#7"
    assert charlie["prs"][0]["number"] == 4

    # Bob's "other" commit must NOT appear in themes
    assert [t["theme_id"] for t in bob["themes"]] == ["face-verification"]

    # Who knows what: single-contributor themes shown first; no "other"
    assert [item["theme_id"] for item in result["who_knows_what"]] == [
        "deployment-ci",
        "face-verification",
    ]
    wkw = {item["theme_id"]: item for item in result["who_knows_what"]}
    assert "other" not in wkw
    assert wkw["face-verification"]["single_contributor"] is False
    assert [p["name"] for p in wkw["face-verification"]["people"]] == ["Alice", "Bob"]
    assert wkw["deployment-ci"]["single_contributor"] is True
    assert [p["name"] for p in wkw["deployment-ci"]["people"]] == ["Charlie"]


def test_people_flags_when_contributor_has_more_than_15_commits() -> None:
    now = datetime(2026, 12, 24, tzinfo=timezone.utc)
    commits = [
        _commit(
            f"{i:040x}",
            datetime(2026, 12, 1 + (i % 20), tzinfo=timezone.utc),
            f"Update face verification step {i}",
            author_name="Alice",
            author_email="alice@dev.local",
            author_login="alice-dev",
            changed_files=["face_verify.py"],
        )
        for i in range(18)
    ]

    result = build_project_people(
        project_id=str(uuid.uuid4()),
        project_name="AttendIQ",
        github_repo="Krishnaraj-06/AttendIQ",
        commits=commits,
        prs=[],
        issues=[],
        now=now,
    )

    alice = result["active_people"][0]
    assert len(alice["recent_commits"]) == 15
    assert alice["has_older_commits"] is True
    assert alice["recent_commits_limit"] == 15
