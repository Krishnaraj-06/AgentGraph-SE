import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.graph.explorer import build_project_graph_explorer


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
    review_count: int = 0,
) -> SimpleNamespace:
    ts = created_at or datetime(2026, 12, 16, tzinfo=timezone.utc)
    return SimpleNamespace(
        number=number,
        title=title,
        body="Fixes #4",
        state=state,
        author=author,
        base_branch="master",
        head_branch="feature/face-auth",
        created_at=ts,
        updated_at=ts,
        merged_at=ts if state == "merged" else None,
        review_count=review_count,
        commit_shas=json.dumps(commit_shas) if commit_shas is not None else None,
        merge_commit_sha=None,
    )


def _issue(issue_key: str, summary: str, *, reporter: str | None = None) -> SimpleNamespace:
    ts = datetime(2026, 12, 15, tzinfo=timezone.utc)
    return SimpleNamespace(
        issue_key=issue_key,
        summary=summary,
        status="open",
        is_closed=False,
        source="github",
        url=f"https://github.com/owner/repo/issues/{issue_key.lstrip('#')}",
        assignee=None,
        reporter=reporter,
        created_at=ts,
        updated_at=ts,
    )


def test_explorer_uses_merged_identities_and_six_entity_types() -> None:
    now = datetime(2026, 12, 24, tzinfo=timezone.utc)
    sha1 = "a" * 40
    sha2 = "b" * 40
    commits = [
        _commit(
            sha1,
            datetime(2026, 12, 14, tzinfo=timezone.utc),
            "Implement face verification pipeline",
            author_name="Krishnaraj Singh",
            author_email="krishna@example.com",
            author_login="Krishnaraj-06",
            changed_files=["app/face_verify.py"],
        ),
        _commit(
            sha2,
            datetime(2026, 12, 16, tzinfo=timezone.utc),
            "Refine face verification thresholds (#4)",
            author_name="Krishnaraj-06",
            author_email="123+Krishnaraj-06@users.noreply.github.com",
            author_login=None,
            changed_files=["app/face_verify.py", "tests/test_face.py"],
        ),
    ]
    prs = [
        _pr(
            3,
            "Add face verification checks",
            author="Krishnaraj-06",
            commit_shas=[sha1, sha2],
            review_count=1,
        )
    ]
    issues = [_issue("#4", "security: tighten face verification checks", reporter="alice-gh")]

    result = build_project_graph_explorer(
        project_id="proj-1",
        project_name="AttendIQ",
        github_repo="Krishnaraj-06/AttendIQ",
        default_branch="master",
        commits=commits,
        prs=prs,
        issues=issues,
        pr_reviewers={3: [{"login": "alice-gh", "state": "APPROVED"}]},
        now=now,
    )

    person_nodes = [n for n in result["nodes"] if n["type"] == "person"]
    krishna_nodes = [n for n in person_nodes if "krishnaraj" in n["label"].lower()]
    # Merged Krishnaraj Singh + Krishnaraj-06 into ONE person node; alice-gh appears from PR review
    assert len(krishna_nodes) == 1
    assert krishna_nodes[0]["label"] == "Krishnaraj Singh"
    assert krishna_nodes[0]["meta"]["merged"] is True
    assert any(n["meta"].get("github_login") == "alice-gh" for n in person_nodes)

    # All 6 types present and all edges real
    node_types = {n["type"] for n in result["nodes"]}
    assert {"person", "theme", "pr", "commit", "issue", "file"} <= node_types

    edge_triples = {(e["type"], e["target"]) for e in result["edges"]}
    assert ("authored", f"commit:{sha1}") in edge_triples
    assert ("authored", "pr:3") in edge_triples
    assert ("changed", "file:app/face_verify.py") in edge_triples
    assert ("includes", f"commit:{sha2}") in edge_triples
    assert ("references", "issue:#4") in edge_triples
    assert ("reviewed", "pr:3") in edge_triples


def test_explorer_respects_confirmed_identity_match_and_no_invented_reviews() -> None:
    now = datetime(2026, 12, 24, tzinfo=timezone.utc)
    sha1 = "c" * 40
    sha2 = "d" * 40
    commits = [
        _commit(
            sha1,
            datetime(2026, 12, 10, tzinfo=timezone.utc),
            "Add deployment workflow",
            author_name="Krishnaraj Singh",
            author_email="personal@dev.local",
            author_login="Krishnaraj-06",
            changed_files=[".github/workflows/ci.yml"],
        ),
        _commit(
            sha2,
            datetime(2026, 12, 12, tzinfo=timezone.utc),
            "Fix deployment workflow triggers",
            author_name="singhkrishnaraj",
            author_email="alt@dev.local",
            author_login=None,
            changed_files=[".github/workflows/ci.yml"],
        ),
    ]
    confirmed = [
        SimpleNamespace(
            source_key="login:krishnaraj-06",
            target_key="email:alt@dev.local",
            status="confirmed",
        )
    ]

    result = build_project_graph_explorer(
        project_id="proj-2",
        project_name="AttendIQ",
        github_repo="Krishnaraj-06/AttendIQ",
        default_branch="master",
        commits=commits,
        prs=[_pr(1, "Setup CI", author="Krishnaraj-06", commit_shas=[sha1], review_count=0)],
        issues=[],
        identity_matches=confirmed,
        pr_reviewers=None,
        now=now,
    )

    person_nodes = [n for n in result["nodes"] if n["type"] == "person"]
    assert len(person_nodes) == 1
    # Never invent 'reviewed' edges when no reviewer data was verified
    assert all(e["type"] != "reviewed" for e in result["edges"])
    # GitHub blob URL uses real default_branch ('master')
    file_node = next(n for n in result["nodes"] if n["type"] == "file")
    assert file_node["url"] == "https://github.com/Krishnaraj-06/AttendIQ/blob/master/.github/workflows/ci.yml"


def test_explorer_emits_activity_date_bounds_and_uncertain_matches() -> None:
    now = datetime(2026, 12, 24, tzinfo=timezone.utc)
    commits = [
        _commit(
            "1" * 40,
            datetime(2025, 10, 1, tzinfo=timezone.utc),
            "Implement face verification service",
            author_name="Krishnaraj Singh",
            author_email="krishna@personal.dev",
            author_login="Krishnaraj-06",
            changed_files=["face_verify.py"],
        ),
        _commit(
            "2" * 40,
            datetime(2026, 12, 16, tzinfo=timezone.utc),
            "Update docs overview",
            author_name="Krishnaraj Singh",
            author_email="krishna@personal.dev",
            author_login="Krishnaraj-06",
            changed_files=["README.md"],
        ),
        _commit(
            "3" * 40,
            datetime(2025, 10, 15, tzinfo=timezone.utc),
            "Add helper utilities",
            author_name="singhkrishnaraj",
            author_email="alt@dev.local",
            author_login=None,
            changed_files=["utils.py"],
        ),
    ]

    result = build_project_graph_explorer(
        project_id="proj-3",
        project_name="AttendIQ",
        github_repo="Krishnaraj-06/AttendIQ",
        default_branch="master",
        commits=commits,
        prs=[],
        issues=[],
        now=now,
    )

    kr = next(n for n in result["nodes"] if n["id"] == "person:login:krishnaraj-06")
    assert kr["date_start"] == "2025-10-01"
    assert kr["date_end"] == "2026-12-16"
    worked_face = next(
        e for e in result["edges"] if e["source"] == kr["id"] and e["target"] == "theme:face-verification"
    )
    assert worked_face["date_start"] == "2025-10-01"
    assert worked_face["date_end"] == "2025-10-01"
    assert len(result["uncertain_identity_matches"]) == 1


def test_explorer_compact_focus_and_search_modes_scale_large_repos() -> None:
    now = datetime(2026, 12, 24, tzinfo=timezone.utc)
    commits = []
    for idx in range(500):
        sha = f"{idx:040x}"
        commits.append(
            _commit(
                sha,
                now - timedelta(hours=idx),
                f"feat(core): update handler_{idx:03d}" if idx > 0 else "fix: needle legacy bug in auth_legacy.py",
                author_name="Alice Chen",
                author_email="alice@example.com",
                author_login="alice-chen",
                changed_files=[f"src/mod_{idx % 40}.py"] + (["src/auth_legacy.py"] if idx == 499 else []),
            )
        )
    prs = [
        _pr(
            idx + 1,
            f"PR #{idx + 1} changes",
            author="alice-chen",
            created_at=now - timedelta(days=idx),
            commit_shas=[commits[idx].sha],
        )
        for idx in range(20)
    ]

    compact = build_project_graph_explorer(
        project_id="proj-large",
        project_name="LargeRepo",
        github_repo="acme/large",
        default_branch="main",
        commits=commits,
        prs=prs,
        issues=[],
        now=now,
        compact_if_large=True,
        max_commits_overview=60,
        max_prs_overview=10,
        max_files_overview=25,
    )
    assert compact["truncated"] is True
    assert compact["mode"] == "compact"
    # Exact repository totals remain accurate even in compact payload mode
    assert compact["counts"]["commit"] == 500
    assert compact["counts"]["pr"] == 20
    assert compact["loaded_counts"]["commit"] == 60
    assert compact["loaded_counts"]["pr"] == 10
    assert compact["loaded_counts"]["file"] <= 25
    assert compact["loaded_counts"]["theme"] <= 120
    loaded_node_ids = {n["id"] for n in compact["nodes"]}
    assert set(compact["overview"]["theme_ids"]).issubset(loaded_node_ids)

    oldest_sha = commits[499].sha
    assert not any(n["id"] == f"commit:{oldest_sha}" for n in compact["nodes"])

    focused = build_project_graph_explorer(
        project_id="proj-large",
        project_name="LargeRepo",
        github_repo="acme/large",
        default_branch="main",
        commits=commits,
        prs=prs,
        issues=[],
        now=now,
        focus_id=f"commit:{oldest_sha}",
    )
    assert focused["mode"] == "focus"
    assert any(n["id"] == f"commit:{oldest_sha}" for n in focused["nodes"])
    assert any(n["id"] == "file:src/auth_legacy.py" for n in focused["nodes"])

    searched = build_project_graph_explorer(
        project_id="proj-large",
        project_name="LargeRepo",
        github_repo="acme/large",
        default_branch="main",
        commits=commits,
        prs=prs,
        issues=[],
        now=now,
        search_query="auth_legacy.py",
    )
    assert searched["mode"] == "search"
    assert any(n["id"] == "file:src/auth_legacy.py" for n in searched["nodes"])
    assert any(n["id"] == f"commit:{oldest_sha}" for n in searched["nodes"])
