import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from app.graph.timeline import (
    BUSY_MONTH_COMMIT_THRESHOLD,
    build_project_timeline,
    classify_commit_theme,
    compute_timeline_fingerprint,
    maybe_refine_theme_labels_with_ai,
)
from app.ingestion.github_client import GitHubClient
from app.ingestion.github_ingestion import GitHubIngestionService
from app.models.engineering import Project


def _commit(
    sha: str,
    committed_at: datetime,
    message: str,
    *,
    author_name: str = "Krishnaraj Singh",
    author_email: str = "krishna@example.com",
    author_login: str | None = "Krishnaraj-06",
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
    state: str = "merged",
    author: str = "Krishnaraj-06",
    head_branch: str = "feature",
    commit_shas: list[str] | None = None,
    created_at: datetime | None = None,
) -> SimpleNamespace:
    ts = created_at or datetime(2026, 4, 1, tzinfo=timezone.utc)
    return SimpleNamespace(
        number=number,
        title=title,
        body="",
        state=state,
        author=author,
        base_branch="main",
        head_branch=head_branch,
        created_at=ts,
        updated_at=ts,
        merged_at=ts if state == "merged" else None,
        commit_shas=json.dumps(commit_shas) if commit_shas is not None else None,
    )


def _issue(
    issue_key: str,
    summary: str,
    *,
    status: str = "open",
    is_closed: bool = False,
) -> SimpleNamespace:
    return SimpleNamespace(
        issue_key=issue_key,
        summary=summary,
        status=status,
        is_closed=is_closed,
        url=f"https://github.com/owner/repo/issues/{issue_key.lstrip('#')}",
    )


def test_timeline_splits_busy_months_orders_newest_first_and_marks_gaps() -> None:
    now = datetime(2026, 4, 20, 12, 0, tzinfo=timezone.utc)
    commits: list[SimpleNamespace] = []

    # Busy month: March 2026 with 16 commits spread across 3 weeks
    for i in range(BUSY_MONTH_COMMIT_THRESHOLD + 1):
        day = 2 + i  # Mar 2 .. Mar 18
        commits.append(
            _commit(
                f"mar{i:037d}",
                datetime(2026, 3, day, 10, 0, tzinfo=timezone.utc),
                "Implement face verification weights and check",
                changed_files=["face-verification.html", "js/weights/face_recognition_model.bin"],
            )
        )

    # Quiet month with >21d gap: January 2026 (2 commits)
    commits.append(
        _commit(
            "jan" + "1" * 37,
            datetime(2026, 1, 10, 9, 0, tzinfo=timezone.utc),
            "Add Dockerfile for deployment",
            changed_files=["Dockerfile", "render.yaml"],
        )
    )

    timeline = build_project_timeline(
        project_id=str(uuid.uuid4()),
        project_name="AttendIQ",
        github_repo="Krishnaraj-06/AttendIQ",
        commits=commits,
        prs=[],
        issues=[],
        now=now,
    )

    items = timeline["items"]
    # Should begin with ongoing inactive gap (Mar 18 -> Apr 20 = 33 days)
    assert items[0]["kind"] == "gap"
    assert items[0]["days"] >= 30

    periods = [i for i in items if i["kind"] == "period"]
    # March 2026 (>= 15 commits) split into multiple weekly periods, January 2026 stays monthly
    assert any(p["granularity"] == "week" and "2026" in p["label"] for p in periods)
    assert periods[-1]["granularity"] == "month"
    assert periods[-1]["label"] == "January 2026"
    # Newest first
    start_dates = [p["start_date"] for p in periods]
    assert start_dates == sorted(start_dates, reverse=True)
    # Gap between Jan 10 and early March
    gaps = [i for i in items if i["kind"] == "gap"]
    assert len(gaps) == 2


def test_vague_messages_without_clear_evidence_go_to_other() -> None:
    vague_no_files = _commit(
        "1" * 40,
        datetime(2026, 3, 10, tzinfo=timezone.utc),
        "New changes",
        changed_files=None,
    )
    tid, label, _ = classify_commit_theme(vague_no_files, [], [])
    assert tid == "other"
    assert label == "Other"

    vague_noise_only = _commit(
        "2" * 40,
        datetime(2026, 3, 11, tzinfo=timezone.utc),
        "Working",
        changed_files=[".local/state/replit/agent/state.json", "attached_assets/screen.png"],
    )
    tid2, label2, _ = classify_commit_theme(vague_noise_only, [], [])
    assert tid2 == "other"
    assert label2 == "Other"

    vague_bulk_mixed = _commit(
        "3" * 40,
        datetime(2026, 3, 12, tzinfo=timezone.utc),
        "New changes",
        changed_files=[f"module_{i}/file_{i}.js" for i in range(30)],
    )
    tid3, _, _ = classify_commit_theme(vague_bulk_mixed, [], [])
    assert tid3 == "other"


def test_grouping_uses_prs_issues_and_files_and_avoids_false_completed() -> None:
    now = datetime(2026, 4, 20, 12, 0, tzinfo=timezone.utc)
    c1_sha = "a" * 40
    c2_sha = "b" * 40
    commits = [
        _commit(
            c1_sha,
            datetime(2026, 4, 15, tzinfo=timezone.utc),
            "Changes",  # vague message, BUT linked to focused issue + changed file
            changed_files=["face-verification.html"],
        ),
        _commit(
            c2_sha,
            datetime(2026, 4, 16, tzinfo=timezone.utc),
            "Wire server-side face matching (#4)",
            changed_files=["server.js", "face-registration.html"],
        ),
    ]
    open_issue = _issue("#4", "security: implement server-side face matching", is_closed=False)

    timeline = build_project_timeline(
        project_id=str(uuid.uuid4()),
        project_name="AttendIQ",
        github_repo="Krishnaraj-06/AttendIQ",
        commits=commits,
        prs=[],
        issues=[open_issue],
        now=now,
    )

    period = next(i for i in timeline["items"] if i["kind"] == "period")
    face_card = period["themes"][0]
    assert face_card["theme_id"] == "face-verification"
    assert face_card["label"] == "Face verification"
    assert face_card["commit_count"] == 2
    assert face_card["related_issues"][0]["issue_key"] == "#4"
    # Must NOT claim "completed" without merged PR / closed issue
    assert "completed" not in face_card["status_note"].lower()
    assert "completed" not in face_card["summary"].lower()
    assert face_card["commits"][0]["github_url"] == f"https://github.com/Krishnaraj-06/AttendIQ/commit/{c2_sha}"


@pytest.mark.asyncio
async def test_ai_label_refinement_blocks_unverified_completed_and_persists_fingerprint() -> None:
    commits = [
        _commit(
            "c" * 40,
            datetime(2026, 4, 10, tzinfo=timezone.utc),
            "Add QR code countdown timer",
            changed_files=["checkin.html", "js/qrcode.js"],
        )
    ]
    fp1 = compute_timeline_fingerprint(commits, [], [])
    fp2 = compute_timeline_fingerprint(commits, [_pr(1, "Add QR timer")], [])
    assert fp1 != fp2

    mock_llm = SimpleNamespace(
        complete=AsyncMock(
            return_value=SimpleNamespace(
                model="gpt-4o-test",
                content=json.dumps(
                    {
                        "qr-checkin": {
                            "label": "QR attendance scanner",
                            "summary": "Added a QR countdown timer across checkin.html and qrcode.js.",
                        },
                        "fake-theme": {
                            "label": "Completed Billing",
                            "summary": "Completed billing system.",
                        },
                    }
                ),
            )
        )
    )

    refined, model_used = await maybe_refine_theme_labels_with_ai(
        clusters={
            "qr-checkin": [
                {
                    "first_line": "Add QR code countdown timer",
                    "clean_files": ["checkin.html", "js/qrcode.js"],
                    "theme_label": "QR attendance & check-in",
                }
            ]
        },
        prs_by_theme={},
        issues_by_theme={},
        llm_provider=mock_llm,
    )

    assert model_used == "gpt-4o-test"
    assert refined == {
        "qr-checkin": {
            "label": "QR attendance scanner",
            "summary": "Added a QR countdown timer across checkin.html and qrcode.js.",
        }
    }


@pytest.mark.asyncio
async def test_backfill_missing_commit_files_respects_github_rate_limit() -> None:
    calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        # Simulate rate limit dropping to the reserve threshold (25) after 2 commit requests
        remaining = str(27 - calls)
        sha = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(
            200,
            headers={"X-RateLimit-Remaining": remaining, "X-RateLimit-Reset": "1799999999"},
            json={
                "sha": sha,
                "stats": {"additions": 3, "deletions": 1},
                "files": [{"filename": "face-verification.html"}],
                "author": {"login": "Krishnaraj-06"},
            },
        )

    client = GitHubClient("test-token")
    await client.close()
    client._http = httpx.AsyncClient(
        base_url="https://api.github.com",
        transport=httpx.MockTransport(handler),
    )

    missing_commits = [
        SimpleNamespace(sha=f"{i:040x}", changed_files=None)
        for i in range(5)
    ]

    db = SimpleNamespace(
        execute=AsyncMock(
            side_effect=[
                SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: missing_commits)),
                SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [])),
                # updates for commits that succeeded before rate limit reserve
                None,
                None,
                None,
                None,
            ]
        ),
        flush=AsyncMock(),
    )

    # Monkeypatch GitHubIngestionService to use our mock transport client
    import app.ingestion.github_ingestion as gi_mod

    orig_cls = gi_mod.GitHubClient
    gi_mod.GitHubClient = Mock(return_value=client)
    try:
        project = Project(
            id=uuid.uuid4(),
            workspace_id=uuid.uuid4(),
            name="AttendIQ",
            github_repo_full_name="Krishnaraj-06/AttendIQ",
        )
        res = await GitHubIngestionService(db).backfill_missing_commit_files(
            project, "test-token", reserve_quota=25, batch_size=2
        )
    finally:
        gi_mod.GitHubClient = orig_cls

    assert res["commits_updated"] == 2
    assert res["remaining_missing_commits"] == 3
    assert res["stopped_for_rate_limit"] is True
    assert res["rate_limit_remaining"] == 25


def test_timeline_card_summaries_strip_prefixes_files_counts_and_merge_text() -> None:
    now = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
    commits = [
        _commit(
            "d" * 40,
            datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc),
            "docs: align README with architecture and demo sections",
            changed_files=["README.md"],
        ),
        _commit(
            "e" * 40,
            datetime(2026, 12, 16, 9, 0, tzinfo=timezone.utc),
            "Merge pull request #3 from Krishnaraj-06/refactor/security-hygiene-modular-tests",
            changed_files=["tests/integration.test.js"],
        ),
        _commit(
            "f" * 40,
            datetime(2026, 12, 16, 8, 0, tzinfo=timezone.utc),
            "refactor: modularize backend and add integration tests",
            changed_files=["tests/integration.test.js"],
        ),
    ]
    prs = [
        _pr(
            3,
            "refactor: modularize backend and add integration tests",
            state="merged",
            commit_shas=["e" * 40, "f" * 40],
            created_at=datetime(2026, 12, 16, 9, 0, tzinfo=timezone.utc),
        )
    ]

    timeline = build_project_timeline(
        project_id=str(uuid.uuid4()),
        project_name="AttendIQ",
        github_repo="Krishnaraj-06/AttendIQ",
        commits=commits,
        prs=prs,
        issues=[],
        now=now,
    )

    period = next(i for i in timeline["items"] if i["kind"] == "period")
    by_theme = {card["theme_id"]: card for card in period["themes"]}

    doc_summary = by_theme["documentation"]["summary"]
    assert doc_summary == "Align README with architecture and demo sections."
    assert "docs:" not in doc_summary.lower()
    assert "README.md" not in doc_summary
    assert "1 commit" not in doc_summary

    refactor_summary = by_theme["backend-refactor"]["summary"]
    assert refactor_summary == "Modularize backend and add integration tests."
    assert "refactor:" not in refactor_summary.lower()
    assert "Merge pull request" not in refactor_summary
    assert "integration.test.js" not in refactor_summary
    assert "commits" not in refactor_summary.lower()

    # Commits retain per-commit PR links so client-side contributor filtering never shows unrelated PRs
    refactor_commits = by_theme["backend-refactor"]["commits"]
    assert all(3 in c["linked_pr_numbers"] for c in refactor_commits)
    doc_commits = by_theme["documentation"]["commits"]
    assert all(c["linked_pr_numbers"] == [] for c in doc_commits)
