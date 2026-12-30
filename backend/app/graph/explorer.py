"""
View 6 (Graph) explorer data builder.

Rules enforced here:
- Uses merged contributor identities from `resolve_contributor_identities`.
- Reuses Timeline classified themes so themes match Timeline and People.
- Includes only real relationships backed by commits, PRs, reviews, files, issues, and classified themes.
- Provides clean typed nodes (person, theme, pr, commit, issue, file) and edges with dates
  so the UI can start from Search + Themes/People, reveal direct connections first,
  group commit nodes, filter by type & date range, and expand incrementally.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from app.graph.insights import _ensure_utc, resolve_contributor_identities
from app.graph.timeline import build_project_timeline

ISSUE_KEY_REF_RE = re.compile(r"\b([A-Z]{2,10}-\d+)\b")
GH_ISSUE_REF_RE = re.compile(r"(?:^|[\s(])#(\d+)\b")


def _parse_changed_files(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [str(f).strip() for f in parsed if str(f).strip()]
    except Exception:
        pass
    return []


def _parse_commit_shas(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [str(s).strip() for s in parsed if str(s).strip()]
    except Exception:
        pass
    return []


def build_project_graph_explorer(
    *,
    project_id: str,
    project_name: str,
    github_repo: str | None,
    default_branch: str | None,
    commits: list[Any],
    prs: list[Any],
    issues: list[Any],
    identity_matches: list[Any] | None = None,
    cached_theme_labels: dict[str, dict[str, str]] | None = None,
    pr_reviewers: dict[int, list[dict[str, str]]] | None = None,
    now: datetime | None = None,
    compact_if_large: bool = False,
    focus_id: str | None = None,
    search_query: str | None = None,
    max_commits_overview: int = 350,
    max_prs_overview: int = 180,
    max_issues_overview: int = 200,
    max_files_overview: int = 250,
    max_themes_overview: int = 120,
    identities: dict[str, Any] | None = None,
    timeline: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Assemble the clean explorer graph for View 6 with 6 entity types:
    person, theme, pr, commit, issue, file.
    """
    ref_now = _ensure_utc(now or datetime.now(timezone.utc))
    repo_url_base = f"https://github.com/{github_repo}" if github_repo else None
    branch_ref = default_branch or "HEAD"

    # Deduplicate commits by SHA, preferring richer records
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

    nodes_by_id: dict[str, dict[str, Any]] = {}
    edges_seen: set[tuple[str, str, str]] = set()
    edges: list[dict[str, Any]] = []

    def add_node(node: dict[str, Any]) -> None:
        nodes_by_id[node["id"]] = node

    def add_edge(
        source: str,
        target: str,
        edge_type: str,
        label: str,
        date_str: str | None = None,
        date_start: str | None = None,
        date_end: str | None = None,
    ) -> None:
        if source == target:
            return
        key = (source, edge_type, target)
        if key in edges_seen:
            return
        edges_seen.add(key)
        edges.append(
            {
                "id": f"{source}__{edge_type}__{target}",
                "source": source,
                "target": target,
                "type": edge_type,
                "label": label,
                "date": date_str,
                "date_start": date_start or date_str,
                "date_end": date_end or date_str,
            }
        )

    # 1. Add merged People nodes and build handle matcher
    handle_to_person_id: dict[str, str] = {}
    person_ids_ordered: list[str] = []
    person_date_bounds: dict[str, list[str]] = defaultdict(list)

    def _record_person_date(p_node_id: str, d_str: str | None) -> None:
        if not d_str:
            return
        bounds = person_date_bounds[p_node_id]
        if not bounds:
            person_date_bounds[p_node_id] = [d_str, d_str]
        else:
            if d_str < bounds[0]:
                bounds[0] = d_str
            if d_str > bounds[1]:
                bounds[1] = d_str

    # Sort people by most recently active (matching People view, never commit-count ranked)
    sorted_people = sorted(
        identities["all_contributors"],
        key=lambda p: (p["last_active_at"], p["name"].casefold()),
        reverse=True,
    )
    sorted_people.sort(key=lambda p: p["last_active_at"], reverse=True)

    for person in sorted_people:
        pid = person["id"]
        node_id = f"person:{pid}"
        gh_login = person.get("github_login")
        last_date = (person.get("last_active_at") or "")[:10] or None
        person_ids_ordered.append(node_id)
        _record_person_date(node_id, last_date)

        add_node(
            {
                "id": node_id,
                "type": "person",
                "label": person["name"],
                "subtitle": f"@{gh_login}" if gh_login else "Local Git author",
                "url": f"https://github.com/{gh_login}" if gh_login else None,
                "date": last_date,
                "date_start": last_date,
                "date_end": last_date,
                "meta": {
                    "contributor_id": pid,
                    "github_login": gh_login,
                    "aliases": person.get("aliases", []),
                    "merged": bool(person.get("merged")),
                    "active_last_30d": bool(person.get("active_last_30d")),
                    "last_active_at": person.get("last_active_at"),
                },
            }
        )

        if gh_login:
            handle_to_person_id[gh_login.lower()] = pid
            handle_to_person_id[f"login:{gh_login.lower()}"] = pid
        if person.get("name"):
            handle_to_person_id[person["name"].strip().lower()] = pid
        for alias in person.get("aliases", []):
            handle_to_person_id[alias.strip().lower()] = pid

    def match_handle(raw: str | None) -> str | None:
        if not raw:
            return None
        key = raw.strip().lower()
        return handle_to_person_id.get(key) or handle_to_person_id.get(f"login:{key}")

    # 2. Index raw commits & collect classified Themes + Commits + Files + Commit->Issue edges
    raw_commit_by_sha = {c.sha: c for c in unique_commits}
    commit_theme_by_sha: dict[str, tuple[str, str]] = {}
    theme_meta: dict[str, dict[str, Any]] = {}
    file_first_date: dict[str, str] = {}
    file_latest_date: dict[str, str] = {}
    file_commit_counts: dict[str, int] = defaultdict(int)
    file_shas: dict[str, list[str]] = defaultdict(list)

    for item in timeline["items"]:
        if item.get("kind") != "period":
            continue
        for card in item.get("themes", []):
            tid = card["theme_id"]
            label = card["label"]

            t_agg = theme_meta.setdefault(
                tid,
                {
                    "theme_id": tid,
                    "label": label,
                    "summary": card.get("summary") or label,
                    "date_start": card.get("date_start"),
                    "date_end": card.get("date_end"),
                    "commit_count": 0,
                    "person_date_bounds": {},
                },
            )
            if card.get("date_start") and (
                not t_agg["date_start"] or card["date_start"] < t_agg["date_start"]
            ):
                t_agg["date_start"] = card["date_start"]
            if card.get("date_end") and (
                not t_agg["date_end"] or card["date_end"] > t_agg["date_end"]
            ):
                t_agg["date_end"] = card["date_end"]
            t_agg["commit_count"] += int(card.get("commit_count") or len(card.get("commits", [])))

            for c in card.get("commits", []):
                sha = c["sha"]
                c_date = (c.get("committed_at") or "")[:10] or None
                commit_theme_by_sha[sha] = (tid, label)
                commit_node_id = f"commit:{sha}"
                person_node_id = f"person:{c['author_id']}"

                raw_c = raw_commit_by_sha.get(sha)
                full_files = (
                    _parse_changed_files(getattr(raw_c, "changed_files", None))
                    if raw_c is not None
                    else list(c.get("changed_files") or [])
                )

                add_node(
                    {
                        "id": commit_node_id,
                        "type": "commit",
                        "label": c["first_line"],
                        "subtitle": f"{c['short_sha']} · {c['author_name']}",
                        "url": c.get("github_url"),
                        "date": c_date,
                        "date_start": c_date,
                        "date_end": c_date,
                        "meta": {
                            "sha": sha,
                            "short_sha": c["short_sha"],
                            "author_id": c["author_id"],
                            "author_name": c["author_name"],
                            "theme_id": tid,
                            "theme_label": label,
                            "committed_at": c.get("committed_at"),
                            "files_fetched": bool(c.get("files_fetched")),
                            "changed_files_count": len(full_files),
                        },
                    }
                )

                if person_node_id in nodes_by_id:
                    add_edge(person_node_id, commit_node_id, "authored", "authored", c_date)
                    _record_person_date(person_node_id, c_date)

                # Only classified themes represent feature expertise/work areas
                if tid != "other":
                    theme_node_id = f"theme:{tid}"
                    add_edge(commit_node_id, theme_node_id, "part_of", "part of", c_date)
                    if person_node_id in nodes_by_id and c_date:
                        p_bounds = t_agg["person_date_bounds"].get(person_node_id)
                        if p_bounds is None:
                            t_agg["person_date_bounds"][person_node_id] = [c_date, c_date]
                        else:
                            if c_date < p_bounds[0]:
                                p_bounds[0] = c_date
                            if c_date > p_bounds[1]:
                                p_bounds[1] = c_date

                # Changed files
                for path in full_files:
                    file_node_id = f"file:{path}"
                    file_commit_counts[path] += 1
                    file_shas[path].append(sha)
                    if c_date:
                        if path not in file_first_date or c_date < file_first_date[path]:
                            file_first_date[path] = c_date
                        if path not in file_latest_date or c_date > file_latest_date[path]:
                            file_latest_date[path] = c_date
                    add_edge(commit_node_id, file_node_id, "changed", "changed", c_date)

    # Create Theme nodes + Person -> Theme edges
    classified_themes = [
        t for tid, t in theme_meta.items() if tid != "other"
    ]
    classified_themes.sort(
        key=lambda t: (t.get("date_end") or "", t["commit_count"]),
        reverse=True,
    )
    overview_theme_ids: list[str] = []
    for t in classified_themes:
        tid = t["theme_id"]
        t_node_id = f"theme:{tid}"
        overview_theme_ids.append(t_node_id)
        add_node(
            {
                "id": t_node_id,
                "type": "theme",
                "label": t["label"],
                "subtitle": f"{t['date_start']} to {t['date_end']}" if t["date_start"] else t["summary"],
                "url": None,
                "date": t.get("date_end"),
                "date_start": t.get("date_start"),
                "date_end": t.get("date_end"),
                "meta": {
                    "theme_id": tid,
                    "summary": t["summary"],
                    "date_start": t["date_start"],
                    "date_end": t["date_end"],
                    "commit_count": t["commit_count"],
                },
            }
        )
        for person_node_id, p_bounds in t["person_date_bounds"].items():
            add_edge(
                person_node_id,
                t_node_id,
                "worked_on",
                "worked on",
                p_bounds[1],
                date_start=p_bounds[0],
                date_end=p_bounds[1],
            )

    # Create File nodes
    for path, count in file_commit_counts.items():
        base = path.rsplit("/", 1)[-1]
        add_node(
            {
                "id": f"file:{path}",
                "type": "file",
                "label": base,
                "subtitle": path,
                "url": f"{repo_url_base}/blob/{branch_ref}/{path}" if repo_url_base else None,
                "date": file_latest_date.get(path),
                "date_start": file_first_date.get(path),
                "date_end": file_latest_date.get(path),
                "meta": {
                    "path": path,
                    "commit_count": count,
                },
            }
        )

    # 3. Create Issue nodes and real Person/Commit relationships
    issues_by_number: dict[int, Any] = {}
    issues_by_key: dict[str, Any] = {}
    for iss in issues:
        issue_node_id = f"issue:{iss.issue_key}"
        iss_dt = getattr(iss, "updated_at", None) or getattr(iss, "created_at", None)
        iss_date = _ensure_utc(iss_dt).date().isoformat() if iss_dt else None
        issues_by_key[iss.issue_key.upper()] = iss
        if iss.issue_key.startswith("#") and iss.issue_key[1:].isdigit():
            issues_by_number[int(iss.issue_key[1:])] = iss

        sprint_name = getattr(iss, "sprint_name", None)
        epic_key = getattr(iss, "epic_key", None)
        story_points = getattr(iss, "story_points", None)
        sub_parts = [str(iss.status or "Unknown"), str(iss.source or "github")]
        if sprint_name:
            sub_parts.append(str(sprint_name))
        if epic_key:
            sub_parts.append(f"Epic {epic_key}")

        add_node(
            {
                "id": issue_node_id,
                "type": "issue",
                "label": f"{iss.issue_key}: {iss.summary}",
                "subtitle": " · ".join(sub_parts),
                "url": getattr(iss, "url", None),
                "date": iss_date,
                "meta": {
                    "issue_key": iss.issue_key,
                    "status": iss.status,
                    "is_closed": bool(iss.is_closed),
                    "source": iss.source,
                    "sprint_name": sprint_name,
                    "epic_key": epic_key,
                    "story_points": story_points,
                    "assignee": getattr(iss, "assignee", None),
                    "reporter": getattr(iss, "reporter", None),
                },
            }
        )

        def _ensure_issue_person_node(person_name: str | None) -> str | None:
            raw = (person_name or "").strip()
            if not raw:
                return None
            pid = match_handle(raw)
            if pid and f"person:{pid}" in nodes_by_id:
                return f"person:{pid}"
            slug = re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-") or "user"
            fallback_node_id = f"person:tracker:{slug}"
            if fallback_node_id not in nodes_by_id:
                add_node(
                    {
                        "id": fallback_node_id,
                        "type": "person",
                        "label": raw,
                        "subtitle": f"{iss.source} participant",
                        "url": None,
                        "date": iss_date,
                        "date_start": iss_date,
                        "date_end": iss_date,
                        "meta": {
                            "contributor_id": f"tracker:{slug}",
                            "github_login": None,
                            "aliases": [],
                            "merged": False,
                            "active_last_30d": False,
                            "last_active_at": iss_date,
                        },
                    }
                )
            return fallback_node_id

        assignee_node = _ensure_issue_person_node(getattr(iss, "assignee", None))
        if assignee_node:
            add_edge(assignee_node, issue_node_id, "assigned", "assigned", iss_date)

        reporter_node = _ensure_issue_person_node(getattr(iss, "reporter", None))
        if reporter_node:
            add_edge(reporter_node, issue_node_id, "reported", "reported", iss_date)

    # Match Commit -> Issue references cleanly from commit messages and branch names
    for c in unique_commits:
        c_node_id = f"commit:{c.sha}"
        if c_node_id not in nodes_by_id:
            continue
        c_date = _ensure_utc(c.committed_at).date().isoformat()
        c_text = f"{c.message or ''} {getattr(c, 'branch', '') or ''}"
        for num_str in GH_ISSUE_REF_RE.findall(c.message or ""):
            iss = issues_by_number.get(int(num_str))
            if iss:
                add_edge(c_node_id, f"issue:{iss.issue_key}", "references", "references", c_date)
        for key_str in ISSUE_KEY_REF_RE.findall(c_text):
            iss = issues_by_key.get(key_str.upper())
            if iss:
                add_edge(c_node_id, f"issue:{iss.issue_key}", "references", "references", c_date)

    # 4. Create Pull Request nodes + authored / reviewed / includes / part_of / references
    for pr in prs:
        pr_node_id = f"pr:{pr.number}"
        pr_dt = _ensure_utc(pr.merged_at or pr.updated_at or pr.created_at)
        pr_date = pr_dt.date().isoformat()
        created_date = _ensure_utc(pr.created_at).date().isoformat()

        add_node(
            {
                "id": pr_node_id,
                "type": "pr",
                "label": f"PR #{pr.number}: {pr.title}",
                "subtitle": f"{pr.state} · {pr.head_branch} → {pr.base_branch}",
                "url": f"{repo_url_base}/pull/{pr.number}" if repo_url_base else None,
                "date": pr_date,
                "meta": {
                    "number": pr.number,
                    "title": pr.title,
                    "state": pr.state,
                    "base_branch": pr.base_branch,
                    "head_branch": pr.head_branch,
                    "review_count": int(getattr(pr, "review_count", 0) or 0),
                    "created_at": _ensure_utc(pr.created_at).isoformat(),
                    "merged_at": _ensure_utc(pr.merged_at).isoformat() if pr.merged_at else None,
                },
            }
        )

        # Authored / opened PR
        author_pid = match_handle(getattr(pr, "author", None))
        if author_pid and f"person:{author_pid}" in nodes_by_id:
            add_edge(f"person:{author_pid}", pr_node_id, "authored", "authored", created_date)
            _record_person_date(f"person:{author_pid}", created_date)

        # Real PR reviewers (if supplied from GitHub review data)
        for rev in (pr_reviewers or {}).get(pr.number, []):
            r_login = (rev.get("login") or "").strip()
            if not r_login:
                continue
            r_pid = match_handle(r_login)
            if r_pid and f"person:{r_pid}" in nodes_by_id:
                r_node_id = f"person:{r_pid}"
            else:
                r_node_id = f"person:login:{r_login.lower()}"
                if r_node_id not in nodes_by_id:
                    person_ids_ordered.append(r_node_id)
                    add_node(
                        {
                            "id": r_node_id,
                            "type": "person",
                            "label": r_login,
                            "subtitle": f"@{r_login}",
                            "url": f"https://github.com/{r_login}",
                            "date": pr_date,
                            "date_start": pr_date,
                            "date_end": pr_date,
                            "meta": {
                                "contributor_id": f"login:{r_login.lower()}",
                                "github_login": r_login,
                                "aliases": [],
                                "merged": False,
                                "active_last_30d": False,
                                "last_active_at": pr_dt.isoformat(),
                            },
                        }
                    )
            add_edge(r_node_id, pr_node_id, "reviewed", "reviewed", pr_date)
            _record_person_date(r_node_id, pr_date)

        # Commits included in PR + Themes touched by PR
        shas_in_pr = set(_parse_commit_shas(getattr(pr, "commit_shas", None)))
        if getattr(pr, "merge_commit_sha", None):
            shas_in_pr.add(pr.merge_commit_sha)
        pr_themes_seen: set[str] = set()
        for sha in shas_in_pr:
            c_node_id = f"commit:{sha}"
            if c_node_id in nodes_by_id:
                c_date = nodes_by_id[c_node_id]["date"] or pr_date
                add_edge(pr_node_id, c_node_id, "includes", "includes", c_date)
                theme_info = commit_theme_by_sha.get(sha)
                if theme_info and theme_info[0] != "other" and theme_info[0] not in pr_themes_seen:
                    pr_themes_seen.add(theme_info[0])
                    add_edge(pr_node_id, f"theme:{theme_info[0]}", "part_of", "part of", pr_date)

        # PR -> Issue references (title, body, and head branch e.g. feat/PAY-42)
        pr_text = f"{pr.title or ''} {getattr(pr, 'body', '') or ''} {getattr(pr, 'head_branch', '') or ''}"
        for num_str in GH_ISSUE_REF_RE.findall(pr_text):
            if int(num_str) != pr.number:
                iss = issues_by_number.get(int(num_str))
                if iss:
                    add_edge(pr_node_id, f"issue:{iss.issue_key}", "references", "references", pr_date)
        for key_str in ISSUE_KEY_REF_RE.findall(pr_text):
            iss = issues_by_key.get(key_str.upper())
            if iss:
                add_edge(pr_node_id, f"issue:{iss.issue_key}", "references", "references", pr_date)

    # Apply accumulated min/max activity bounds onto person nodes
    for p_node_id, bounds in person_date_bounds.items():
        if p_node_id in nodes_by_id:
            nodes_by_id[p_node_id]["date_start"] = bounds[0]
            nodes_by_id[p_node_id]["date_end"] = bounds[1]

    # Prune dangling edges (safety guard) and compute date bounds
    valid_edges = [
        e for e in edges if e["source"] in nodes_by_id and e["target"] in nodes_by_id
    ]
    all_nodes = list(nodes_by_id.values())
    all_dates = [
        d
        for n in all_nodes
        for d in (n.get("date_start") or n.get("date"), n.get("date_end") or n.get("date"))
        if d
    ]

    counts_by_type: dict[str, int] = defaultdict(int)
    for n in all_nodes:
        counts_by_type[n["type"]] += 1

    exact_counts = {
        "person": counts_by_type["person"],
        "theme": counts_by_type["theme"],
        "pr": counts_by_type["pr"],
        "commit": counts_by_type["commit"],
        "issue": counts_by_type["issue"],
        "file": counts_by_type["file"],
        "edges": len(valid_edges),
    }

    output_nodes = all_nodes
    output_edges = valid_edges
    output_overview_theme_ids = overview_theme_ids
    truncated = False
    mode = "full"

    if focus_id and focus_id in nodes_by_id:
        adj: dict[str, list[str]] = defaultdict(list)
        for e in valid_edges:
            adj[e["source"]].append(e["target"])
            adj[e["target"]].append(e["source"])

        kept_ids: set[str] = {focus_id, *overview_theme_ids, *person_ids_ordered}
        hop1_raw = [nid for nid in adj.get(focus_id, []) if nid in nodes_by_id]
        # Prefer PRs, issues, themes, people, then newest commits/top files
        _type_prio = {"theme": 0, "person": 1, "pr": 2, "issue": 3, "file": 4, "commit": 5}
        hop1_sorted = sorted(
            hop1_raw,
            key=lambda nid: (
                _type_prio.get(nodes_by_id[nid]["type"], 9),
                nodes_by_id[nid].get("date") or "",
            ),
            reverse=False,
        )
        # Keep up to 450 direct neighbors (with commits sorted newest-first when capped)
        hop1_non_commit = [nid for nid in hop1_sorted if nodes_by_id[nid]["type"] != "commit"]
        hop1_commits = sorted(
            [nid for nid in hop1_raw if nodes_by_id[nid]["type"] == "commit"],
            key=lambda nid: nodes_by_id[nid].get("date") or "",
            reverse=True,
        )[:250]
        hop1_kept = (hop1_non_commit[:300] + hop1_commits)
        kept_ids.update(hop1_kept)

        # Hop 2 (capped cleanly for interactive expansion without overloading giant graphs)
        hop2_budget = 350
        for nid in hop1_kept:
            if hop2_budget <= 0:
                break
            nbrs = adj.get(nid, [])
            for n2 in nbrs[:25]:
                if n2 not in kept_ids and n2 in nodes_by_id:
                    kept_ids.add(n2)
                    hop2_budget -= 1
                    if hop2_budget <= 0:
                        break

        output_nodes = [n for n in all_nodes if n["id"] in kept_ids]
        output_edges = [e for e in valid_edges if e["source"] in kept_ids and e["target"] in kept_ids]
        truncated = len(output_nodes) < len(all_nodes)
        mode = "focus"

    elif search_query and search_query.strip():
        q_low = search_query.strip().lower()
        adj = defaultdict(list)
        for e in valid_edges:
            adj[e["source"]].append(e["target"])
            adj[e["target"]].append(e["source"])

        matched_ids: list[str] = []
        for n in all_nodes:
            meta = n.get("meta") or {}
            hay = " ".join(
                str(v)
                for v in (
                    n.get("label", ""),
                    n.get("subtitle", ""),
                    n.get("type", ""),
                    meta.get("sha", ""),
                    meta.get("issue_key", ""),
                    meta.get("number", ""),
                    meta.get("path", ""),
                )
                if v
            ).lower()
            if q_low in hay:
                matched_ids.append(n["id"])
                if len(matched_ids) >= 60:
                    break

        kept_ids = set(matched_ids) | set(overview_theme_ids) | set(person_ids_ordered)
        hop_budget = 320
        for mid in matched_ids:
            if hop_budget <= 0:
                break
            for nbr in adj.get(mid, [])[:15]:
                if nbr not in kept_ids and nbr in nodes_by_id:
                    kept_ids.add(nbr)
                    hop_budget -= 1
                    if hop_budget <= 0:
                        break

        output_nodes = [n for n in all_nodes if n["id"] in kept_ids]
        output_edges = [e for e in valid_edges if e["source"] in kept_ids and e["target"] in kept_ids]
        truncated = len(output_nodes) < len(all_nodes)
        mode = "search"

    elif compact_if_large and (
        counts_by_type["commit"] > max_commits_overview
        or counts_by_type["pr"] > max_prs_overview
        or counts_by_type["file"] > max_files_overview
        or counts_by_type["theme"] > max_themes_overview
        or len(all_nodes) > 850
        or len(valid_edges) > 2500
    ):
        # Cap themes on huge repos while keeping core & highest-commit themes first
        kept_theme_ids = overview_theme_ids[:max_themes_overview]
        output_overview_theme_ids = kept_theme_ids
        kept_ids = set(kept_theme_ids) | set(person_ids_ordered)

        pr_nodes = sorted(
            [n for n in all_nodes if n["type"] == "pr"],
            key=lambda n: (
                0 if (n.get("meta") or {}).get("state") == "open" else 1,
                n.get("date") or "",
            ),
            reverse=False,
        )
        # Keep open PRs first, then newest PRs by date descending
        open_prs_list = [n for n in pr_nodes if (n.get("meta") or {}).get("state") == "open"]
        other_prs_list = sorted(
            [n for n in pr_nodes if (n.get("meta") or {}).get("state") != "open"],
            key=lambda n: n.get("date") or "",
            reverse=True,
        )
        kept_prs = (open_prs_list + other_prs_list)[:max_prs_overview]
        kept_pr_ids = {n["id"] for n in kept_prs}
        kept_ids.update(kept_pr_ids)

        issue_nodes = [n for n in all_nodes if n["type"] == "issue"]
        open_issues_list = [n for n in issue_nodes if not (n.get("meta") or {}).get("is_closed")]
        closed_issues_list = sorted(
            [n for n in issue_nodes if (n.get("meta") or {}).get("is_closed")],
            key=lambda n: n.get("date") or "",
            reverse=True,
        )
        kept_ids.update(n["id"] for n in (open_issues_list + closed_issues_list)[:max_issues_overview])

        # Commits linked to kept PRs + newest commits up to cap
        pr_linked_commit_ids = {
            e["target"]
            for e in valid_edges
            if e["type"] == "includes" and e["source"] in kept_pr_ids
        }
        commit_nodes = sorted(
            [n for n in all_nodes if n["type"] == "commit"],
            key=lambda n: (1 if n["id"] in pr_linked_commit_ids else 0, n.get("date") or ""),
            reverse=True,
        )
        kept_ids.update(n["id"] for n in commit_nodes[:max_commits_overview])

        # Top hotspot files
        file_nodes = sorted(
            [n for n in all_nodes if n["type"] == "file"],
            key=lambda n: (
                int((n.get("meta") or {}).get("commit_count") or 0),
                n.get("date") or "",
            ),
            reverse=True,
        )
        kept_ids.update(n["id"] for n in file_nodes[:max_files_overview])

        output_nodes = [n for n in all_nodes if n["id"] in kept_ids]
        output_edges = [e for e in valid_edges if e["source"] in kept_ids and e["target"] in kept_ids]
        truncated = True
        mode = "compact"

    loaded_by_type: dict[str, int] = defaultdict(int)
    for n in output_nodes:
        loaded_by_type[n["type"]] += 1

    return {
        "project_id": project_id,
        "project_name": project_name,
        "github_repo": github_repo,
        "default_branch": branch_ref,
        "min_date": min(all_dates) if all_dates else None,
        "max_date": max(all_dates) if all_dates else None,
        "truncated": truncated,
        "mode": mode,
        "counts": exact_counts,
        "loaded_counts": {
            "person": loaded_by_type["person"],
            "theme": loaded_by_type["theme"],
            "pr": loaded_by_type["pr"],
            "commit": loaded_by_type["commit"],
            "issue": loaded_by_type["issue"],
            "file": loaded_by_type["file"],
            "edges": len(output_edges),
        },
        "overview": {
            "theme_ids": output_overview_theme_ids,
            "person_ids": person_ids_ordered,
        },
        "uncertain_identity_matches": identities["uncertain_matches"],
        "nodes": output_nodes,
        "edges": output_edges,
    }
