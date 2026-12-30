"""
View 3 (People) analytics helpers.

Rules enforced here:
- Resolves merged contributor identities using GitHub logins + confirmed matches
  and surfaces uncertain matches for user confirmation (never auto-merges by name).
- Reuses Timeline themes per commit so People and Timeline stay consistent.
- Unclassified ("other") commits are never used to claim expertise.
- Sorts contributors strictly by most recently active (never by commit count).
- Separates active contributors (last 30 days) from earlier contributors.
- Never includes commit-count rankings, scores, or leaderboards.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from app.graph.insights import _ensure_utc, resolve_contributor_identities
from app.graph.timeline import (
    build_project_timeline,
    clean_commit_summary_title,
    is_vague_message,
)

MAX_RECENT_COMMITS_PER_PERSON = 15


def _build_person_work_summary(
    themes: list[dict[str, str]],
    recent_commits: list[dict[str, Any]],
    prs: list[dict[str, Any]],
) -> str:
    """
    Build one plain-English sentence summarizing recent work strictly from
    real themes, cleaned commit titles, or PR titles—without commit counts.
    """
    recent_clean_titles: list[str] = []
    for c in recent_commits:
        if c["theme_id"] == "other":
            continue
        if is_vague_message(c["first_line"]):
            continue
        cleaned = clean_commit_summary_title(c["first_line"])
        if cleaned:
            recent_clean_titles.append(cleaned.rstrip("."))

    if not recent_clean_titles:
        for pr in prs:
            if not is_vague_message(pr["title"]):
                cleaned = clean_commit_summary_title(pr["title"])
                if cleaned:
                    recent_clean_titles.append(cleaned.rstrip("."))
                    break

    theme_labels = [t["label"] for t in themes[:2]]

    if theme_labels and recent_clean_titles:
        area_str = (
            theme_labels[0]
            if len(theme_labels) == 1
            else f"{theme_labels[0]} and {theme_labels[1]}"
        )
        snippet = recent_clean_titles[0][:95].rstrip(" ,;:-")
        return f"Worked on {area_str}, recently: {snippet}."

    if theme_labels:
        area_str = (
            theme_labels[0]
            if len(theme_labels) == 1
            else f"{theme_labels[0]} and {theme_labels[1]}"
        )
        return f"Worked on {area_str}."

    if prs:
        pr = prs[0]
        cleaned_pr = clean_commit_summary_title(pr["title"]) or pr["title"]
        verb = "Merged" if pr["state"] == "merged" else "Worked on"
        return f"{verb} PR #{pr['number']}: {cleaned_pr.rstrip('.')}."

    # Only unclassified commits exist — do not invent expertise
    non_vague_other = [
        clean_commit_summary_title(c["first_line"])
        for c in recent_commits
        if c["first_line"] and not is_vague_message(c["first_line"])
    ]
    non_vague_other = [t for t in non_vague_other if t]
    if non_vague_other:
        return non_vague_other[0][:120]

    return "Recorded commits without enough specific file or PR evidence to identify a feature theme."


def build_project_people(
    *,
    project_id: str,
    project_name: str,
    github_repo: str | None,
    commits: list[Any],
    prs: list[Any],
    issues: list[Any],
    identity_matches: list[Any] | None = None,
    cached_theme_labels: dict[str, dict[str, str]] | None = None,
    now: datetime | None = None,
    identities: dict[str, Any] | None = None,
    timeline: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Build the full View 3 People payload from real repository data.
    """
    ref_now = _ensure_utc(now or datetime.now(timezone.utc))

    # Deduplicate commits by SHA cleanly before building timeline + identities
    dedup: dict[str, Any] = {}
    for c in commits:
        existing = dedup.get(c.sha)
        if existing is None:
            dedup[c.sha] = c
        else:
            existing_score = (1 if existing.changed_files else 0) + (
                1 if getattr(existing, "author_login", None) else 0
            )
            new_score = (1 if c.changed_files else 0) + (
                1 if getattr(c, "author_login", None) else 0
            )
            if new_score > existing_score:
                dedup[c.sha] = c
    unique_commits = list(dedup.values())

    if identities is None:
        identities = resolve_contributor_identities(
            unique_commits, prs, matches=identity_matches, now=ref_now
        )
    if timeline is None:
        timeline = build_project_timeline(
            project_id=project_id,
            project_name=project_name,
            github_repo=github_repo,
            commits=unique_commits,
            prs=prs,
            issues=issues,
            identity_matches=identity_matches,
            cached_theme_labels=cached_theme_labels,
            now=ref_now,
            identities=identities,
        )

    repo_url_base = f"https://github.com/{github_repo}" if github_repo else None
    all_contributors = identities["all_contributors"]

    # Map normalized handles/names -> resolved contributor id
    handle_to_person_id: dict[str, str] = {}
    for person in all_contributors:
        pid = person["id"]
        if person.get("github_login"):
            handle_to_person_id[person["github_login"].lower()] = pid
        if person.get("name"):
            handle_to_person_id[person["name"].strip().lower()] = pid
        for alias in person.get("aliases", []):
            handle_to_person_id[alias.strip().lower()] = pid

    def match_handle(raw: str | None) -> str | None:
        if not raw:
            return None
        key = raw.strip().lower()
        return handle_to_person_id.get(key) or handle_to_person_id.get(f"login:{key}")

    # Collect per-person commits & classified themes from Timeline
    commits_by_person: dict[str, list[dict[str, Any]]] = defaultdict(list)
    themes_by_person: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    issues_by_person: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    theme_people_map: dict[str, dict[str, Any]] = {}

    for item in timeline["items"]:
        if item.get("kind") != "period":
            continue
        for card in item.get("themes", []):
            tid = card["theme_id"]
            label = card["label"]
            for c in card["commits"]:
                pid = c["author_id"]
                commits_by_person[pid].append(
                    {
                        "sha": c["sha"],
                        "short_sha": c["short_sha"],
                        "first_line": c["first_line"],
                        "committed_at": c["committed_at"],
                        "github_url": c["github_url"],
                        "theme_id": tid,
                        "theme_label": label,
                        "changed_files": c["changed_files"],
                        "changed_files_total": c["changed_files_total"],
                        "files_fetched": c["files_fetched"],
                    }
                )

                # Rule: unclassified ("other") commits must NOT claim expertise
                if tid != "other":
                    existing_t = themes_by_person[pid].get(tid)
                    if existing_t is None or c["committed_at"] > existing_t["last_at"]:
                        themes_by_person[pid][tid] = {
                            "theme_id": tid,
                            "label": label,
                            "last_at": c["committed_at"],
                        }

                    t_entry = theme_people_map.setdefault(
                        tid,
                        {
                            "theme_id": tid,
                            "label": label,
                            "last_at": c["committed_at"],
                            "people": {},
                        },
                    )
                    if c["committed_at"] > t_entry["last_at"]:
                        t_entry["last_at"] = c["committed_at"]
                    p_entry = t_entry["people"].get(pid)
                    if p_entry is None or c["committed_at"] > p_entry["last_active_at"]:
                        t_entry["people"][pid] = {
                            "id": pid,
                            "name": c["author_name"],
                            "github_login": c["author_login"],
                            "github_url": (
                                f"https://github.com/{c['author_login']}"
                                if c.get("author_login")
                                else None
                            ),
                            "last_active_at": c["committed_at"],
                        }

                for iss in card.get("related_issues", []):
                    issues_by_person[pid].setdefault(
                        iss["issue_key"],
                        {
                            "issue_key": iss["issue_key"],
                            "summary": iss["summary"],
                            "status": iss["status"],
                            "is_closed": iss["is_closed"],
                            "url": iss.get("url"),
                            "role": "referenced",
                        },
                    )

    # Map PRs to resolved people
    prs_by_person: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for pr in prs:
        pid = match_handle(getattr(pr, "author", None))
        if not pid:
            continue
        pr_dt = _ensure_utc(pr.merged_at or pr.updated_at or pr.created_at)
        prs_by_person[pid].append(
            {
                "number": pr.number,
                "title": pr.title,
                "state": pr.state,
                "url": f"{repo_url_base}/pull/{pr.number}" if repo_url_base else None,
                "created_at": _ensure_utc(pr.created_at).isoformat(),
                "merged_at": _ensure_utc(pr.merged_at).isoformat() if pr.merged_at else None,
                "_sort_dt": pr_dt.isoformat(),
            }
        )

    # Map Issue assignee & reporter to resolved people
    for iss in issues:
        for attr, role in (("assignee", "assigned"), ("reporter", "reported")):
            pid = match_handle(getattr(iss, attr, None))
            if pid:
                existing = issues_by_person[pid].get(iss.issue_key)
                if existing is None or existing["role"] == "referenced":
                    issues_by_person[pid][iss.issue_key] = {
                        "issue_key": iss.issue_key,
                        "summary": iss.summary,
                        "status": iss.status,
                        "is_closed": bool(iss.is_closed),
                        "url": iss.url,
                        "role": role,
                    }

    # Assemble person cards sorted strictly by most recently active
    people_cards: list[dict[str, Any]] = []
    for person in all_contributors:
        pid = person["id"]
        all_p_commits = sorted(
            commits_by_person.get(pid, []),
            key=lambda c: c["committed_at"],
            reverse=True,
        )
        p_commits = all_p_commits[:MAX_RECENT_COMMITS_PER_PERSON]
        has_older_commits = len(all_p_commits) > MAX_RECENT_COMMITS_PER_PERSON

        p_themes = [
            {"theme_id": t["theme_id"], "label": t["label"]}
            for t in sorted(
                themes_by_person.get(pid, {}).values(),
                key=lambda t: t["last_at"],
                reverse=True,
            )
        ]

        p_prs = [
            {k: v for k, v in pr.items() if k != "_sort_dt"}
            for pr in sorted(
                prs_by_person.get(pid, []),
                key=lambda pr: pr["_sort_dt"],
                reverse=True,
            )
        ]

        p_issues = sorted(
            issues_by_person.get(pid, {}).values(),
            key=lambda i: (0 if not i["is_closed"] else 1, i["issue_key"]),
        )

        gh_login = person.get("github_login")
        summary = _build_person_work_summary(p_themes, p_commits, p_prs)

        people_cards.append(
            {
                "id": pid,
                "name": person["name"],
                "github_login": gh_login,
                "github_url": f"https://github.com/{gh_login}" if gh_login else None,
                "aliases": person.get("aliases", []),
                "merged": bool(person.get("merged")),
                "last_active_at": person["last_active_at"],
                "active_last_30d": bool(person["active_last_30d"]),
                "recent_work_summary": summary,
                "themes": p_themes,
                "prs": p_prs,
                "issues": p_issues,
                "recent_commits": p_commits,
                "has_older_commits": has_older_commits,
                "recent_commits_limit": MAX_RECENT_COMMITS_PER_PERSON,
            }
        )

    # Sort strictly by most recently active (never by commit count)
    people_cards.sort(key=lambda p: (p["last_active_at"], p["name"].casefold()), reverse=True)
    # Tie-break equal timestamps alphabetically without changing descending recency
    people_cards.sort(key=lambda p: p["last_active_at"], reverse=True)

    active_people = [p for p in people_cards if p["active_last_30d"]]
    earlier_people = [p for p in people_cards if not p["active_last_30d"]]

    who_knows_what: list[dict[str, Any]] = []
    for t_entry in sorted(
        theme_people_map.values(),
        key=lambda t: (
            0 if len(t["people"]) == 1 else 1,
            -_ensure_utc(datetime.fromisoformat(t["last_at"])).timestamp(),
            t["label"].casefold(),
        ),
    ):
        people_list = sorted(
            t_entry["people"].values(),
            key=lambda p: p["last_active_at"],
            reverse=True,
        )
        who_knows_what.append(
            {
                "theme_id": t_entry["theme_id"],
                "label": t_entry["label"],
                "people": people_list,
                "single_contributor": len(people_list) == 1,
            }
        )

    return {
        "project_id": project_id,
        "project_name": project_name,
        "github_repo": github_repo,
        "active_people": active_people,
        "earlier_people": earlier_people,
        "who_knows_what": who_knows_what,
        "uncertain_identity_matches": identities["uncertain_matches"],
        "resolved_identity_matches": identities["resolved_matches"],
    }
