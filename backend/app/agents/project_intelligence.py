"""
Unified Project Intelligence & Retrieval Engine for AI Copilot.

Combines all six Project Intelligence views (Overview, Timeline, People,
GitHub Health, Next Steps, Explorer Graph) with full deduplicated commit,
PR, issue, Jira, and file indexes so Copilot answers any project question
strictly from real repository records and never invents unverified metrics.
"""

from __future__ import annotations

import asyncio
import calendar
from collections import Counter, OrderedDict, defaultdict
from datetime import datetime, timedelta, timezone
from itertools import combinations
import json
import math
import re
import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.graph.explorer import build_project_graph_explorer
from app.graph.health import build_github_health
from app.graph.insights import (
    _ensure_utc,
    build_commit_timeline,
    build_overview_summary,
    extract_github_noreply_login,
    resolve_contributor_identities,
)
from app.graph.next_steps import build_next_steps
from app.graph.people import build_project_people
from app.graph.timeline import (
    build_project_timeline,
    compute_timeline_fingerprint,
    is_vague_message,
    parse_changed_files,
    split_clean_and_noise_files,
)
from app.models.engineering import (
    Commit,
    ContributorIdentityMatch,
    GraphBuildJob,
    Issue,
    JiraIssue,
    NextStepDecision,
    Project,
    ProjectTimelineCache,
    PullRequest,
)

logger = get_logger(__name__)

SHA_TOKEN_RE = re.compile(r"\b([0-9a-f]{6,40})\b", re.IGNORECASE)
PR_EXPLICIT_RE = re.compile(r"(?:pull\s+request|pr)\s*#?\s*(\d+)\b", re.IGNORECASE)
ISSUE_EXPLICIT_RE = re.compile(r"(?:issue|bug|ticket|task)\s*#?\s*(\d+)\b", re.IGNORECASE)

_INTELLIGENCE_CACHE_MAX = 8
_INTELLIGENCE_CACHE_TTL_SEC = 120.0
_LIVE_GITHUB_CACHE_TTL_SEC = 60.0
_INTELLIGENCE_CACHE: OrderedDict[str, tuple[float, tuple[Any, ...], dict[str, Any]]] = OrderedDict()
_LIVE_GITHUB_CACHE: OrderedDict[str, tuple[float, dict[str, Any]]] = OrderedDict()


def invalidate_project_intelligence_cache(project_id: Any = None) -> None:
    """Evict cached ProjectIntelligence and live GitHub health snapshots after mutations."""
    if project_id is None:
        _INTELLIGENCE_CACHE.clear()
        _LIVE_GITHUB_CACHE.clear()
        return
    prefix = f"{project_id}:"
    for cache in (_INTELLIGENCE_CACHE, _LIVE_GITHUB_CACHE):
        for key in [k for k in cache.keys() if k.startswith(prefix)]:
            cache.pop(key, None)
HASH_NUM_RE = re.compile(r"#(\d+)\b")
JIRA_KEY_RE = re.compile(r"\b([A-Z]{2,10}-\d+)\b", re.IGNORECASE)
YEAR_MONTH_RE = re.compile(r"\b(20\d{2})[-/](0?[1-9]|1[0-2])\b")
MONTH_YEAR_RE = re.compile(
    r"\b("
    r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?"
    r")\.?(?:\s*,?\s*(20\d{2}))?\b",
    re.IGNORECASE,
)

MONTH_NAME_TO_NUM = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

STOPWORDS = {
    "a", "about", "across", "active", "all", "already", "an", "and", "any",
    "anybody", "anyone", "anything", "app", "apps", "are", "as", "ask",
    "asking", "asks", "at", "bad",
    "be", "been", "better", "between", "big", "brief", "built", "but", "by",
    "can", "case", "change", "changed", "changes", "code", "commit", "commits",
    "completely", "contributor", "contributors", "could", "current",
    "currently", "date", "dates", "detail", "details", "developer",
    "developers", "did", "do", "does", "done", "duplicate", "each", "easy",
    "else", "even", "ever", "every", "everything", "exist", "existing",
    "exists", "explain", "feel", "file", "files", "find", "fine", "for",
    "from", "general", "get", "git", "github", "give", "going", "good",
    "graph", "great", "happened", "happens", "has", "have", "health", "hello",
    "help", "here", "hey", "hi", "history", "how", "idea", "if", "important",
    "in", "info", "information", "into", "introduce", "is", "issue", "issues",
    "it", "its", "jira", "just", "kind", "know", "kya", "last", "latest",
    "layman", "like", "list", "look", "main", "make", "many", "master", "me",
    "mean", "meaning", "means", "more", "most", "much", "name", "need",
    "needs", "newcomer", "next", "no", "non", "normal", "not", "now", "of",
    "on", "one", "only", "open", "or", "other", "our", "outside", "outsider",
    "overall", "overview", "people", "person", "plain", "please", "possible",
    "pr", "problem", "problems", "progress", "project", "projects", "prs",
    "pull", "purpose", "question", "random", "ready", "real", "really",
    "recent", "recently", "related", "repo", "repository", "request",
    "requests", "review", "risk", "risks", "safe", "same", "say", "see",
    "shape", "should", "show", "simple", "simply", "since", "small", "some",
    "somebody", "someone", "something", "sprint", "status", "step", "steps",
    "suggest", "suggested", "summary", "sure", "sync", "synced", "system",
    "take", "technical", "tell", "than", "thanks", "that", "the", "their",
    "them", "theme", "themes", "there", "these", "they", "thing", "things",
    "think", "this", "those", "timeline", "to", "today", "top", "touched",
    "type", "understand", "update", "updated", "use", "used", "using", "was",
    "way", "we", "well", "were", "what", "when", "where", "which", "who",
    "whole", "why", "will", "with", "words", "work", "worked", "working",
    "workspace", "worth", "would", "wrong", "you", "your",
}

QUERY_SYNONYM_MAP: dict[str, tuple[str, ...]] = {
    "login": ("auth", "login", "session"),
    "signin": ("auth", "login", "session"),
    "biometric": ("face", "verification", "matching"),
    "camera": ("face", "scanner", "qr"),
    "qr": ("qr", "scanner", "checkin", "attendance"),
    "scanner": ("scanner", "qr", "checkin", "attendance"),
    "attendance": ("attendance", "qr", "checkin", "faculty", "student"),
    "checkin": ("checkin", "qr", "attendance"),
    "map": ("maplibre", "civicmap", "spatial", "coordinates"),
    "location": ("maplibre", "spatial", "coordinates"),
    "complaint": ("complaint", "grievance", "issue"),
    "grievance": ("grievance", "complaint", "civic"),
    "deploy": ("docker", "dockerfile", "render", "railway", "ci", "workflow"),
    "deployment": ("docker", "dockerfile", "render", "railway", "ci"),
    "hosting": ("render", "railway", "docker"),
    "ui": ("dashboard", "page", "frontend", "html", "css", "landing"),
    "docs": ("readme", "license", "documentation"),
    "documentation": ("readme", "license", "documentation"),
}

FOLLOWUP_CUES_RE = re.compile(
    r"\b(it|its|that|those|them|they|their|he|his|she|her|this|"
    r"more|elaborate|explain further|what else|tell me more|how to fix|"
    r"which files did|what files did)\b",
    re.IGNORECASE,
)
PROJECT_REFERENTIAL_PHRASE_RE = re.compile(
    r"\b(?:this|that|the|your|our)\s+"
    r"(?:project|proejct|projct|projet|porject|repo|repository|repostory|repositry|codebase|app|application|system|workspace)\b",
    re.IGNORECASE,
)
_TYPO_NORMALIZATIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:proejct|projct|projet|porject|proeject)\b", re.IGNORECASE), "project"),
    (re.compile(r"\b(?:repostory|repositry|reposotry)\b", re.IGNORECASE), "repository"),
    (re.compile(r"\b(?:contirbutor|contributer)\b", re.IGNORECASE), "contributor"),
    (re.compile(r"\b(?:knoledge|knowlege)\b", re.IGNORECASE), "knowledge"),
    (re.compile(r"\b(?:summry|sumary)\b", re.IGNORECASE), "summary"),
)


def _normalize_query_typos(text: str) -> str:
    out = text
    for pat, repl in _TYPO_NORMALIZATIONS:
        out = pat.sub(repl, out)
    return out


def dedup_commits(commits: list[Any]) -> list[Any]:
    """Deduplicate Commit rows by SHA, keeping the richest metadata record."""
    dedup: dict[str, Any] = {}
    for c in commits:
        existing = dedup.get(c.sha)
        if existing is None:
            dedup[c.sha] = c
            continue
        existing_score = (
            (1 if getattr(existing, "changed_files", None) else 0)
            + (1 if getattr(existing, "author_login", None) else 0)
            + (1 if getattr(existing, "on_default_branch", None) is not None else 0)
        )
        new_score = (
            (1 if getattr(c, "changed_files", None) else 0)
            + (1 if getattr(c, "author_login", None) else 0)
            + (1 if getattr(c, "on_default_branch", None) is not None else 0)
        )
        if new_score > existing_score:
            dedup[c.sha] = c

    return sorted(
        dedup.values(),
        key=lambda c: _ensure_utc(c.committed_at),
        reverse=True,
    )


def _tokenize_query(text: str) -> list[str]:
    tokens = [
        tok
        for tok in re.split(r"[^a-z0-9_./-]+", text.lower())
        if len(tok) >= 2 and tok not in STOPWORDS
    ]
    seen: set[str] = set()
    ordered: list[str] = []
    for t in tokens:
        if t not in seen:
            seen.add(t)
            ordered.append(t)
    return ordered


def _build_unified_issues(
    issues: list[Any],
    jira_issues: list[Any],
    commits_catalog: list[dict[str, Any]],
    prs_catalog: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Combine Issue and legacy JiraIssue records into one searchable catalog."""
    commits_by_issue: dict[str, list[dict[str, str]]] = defaultdict(list)
    for c in commits_catalog:
        for ikey in c.get("linked_issue_keys", []):
            commits_by_issue[ikey.upper()].append(
                {
                    "sha": c["short_sha"],
                    "full_sha": c["sha"],
                    "first_line": c["first_line"],
                    "author_name": c["author_name"],
                    "committed_at": c["committed_at"],
                }
            )

    prs_by_issue: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for pr in prs_catalog:
        for ikey in pr.get("linked_issue_keys", []):
            prs_by_issue[ikey.upper()].append(
                {
                    "number": pr["number"],
                    "title": pr["title"],
                    "state": pr["state"],
                }
            )

    merged_by_key: dict[str, dict[str, Any]] = {}
    for iss in issues:
        key = (getattr(iss, "issue_key", None) or "").strip()
        if not key:
            continue
        ukey = key.upper()
        merged_by_key[ukey] = {
            "issue_key": key,
            "external_id": getattr(iss, "external_id", None),
            "source": getattr(iss, "source", "github"),
            "summary": getattr(iss, "summary", "") or "",
            "description": getattr(iss, "description", None),
            "status": getattr(iss, "status", "Unknown") or "Unknown",
            "priority": getattr(iss, "priority", None),
            "issue_type": getattr(iss, "issue_type", None),
            "url": getattr(iss, "url", None),
            "assignee": getattr(iss, "assignee", None),
            "reporter": getattr(iss, "reporter", None),
            "sprint_name": getattr(iss, "sprint_name", None),
            "epic_key": getattr(iss, "epic_key", None),
            "epic_summary": getattr(iss, "epic_summary", None),
            "story_points": getattr(iss, "story_points", None),
            "is_closed": bool(getattr(iss, "is_closed", False)),
            "created_at": (
                _ensure_utc(iss.created_at).isoformat()
                if getattr(iss, "created_at", None)
                else None
            ),
            "updated_at": (
                _ensure_utc(iss.updated_at).isoformat()
                if getattr(iss, "updated_at", None)
                else None
            ),
            "linked_commits": commits_by_issue.get(ukey, []),
            "linked_prs": prs_by_issue.get(ukey, []),
        }

    done_statuses = {"done", "closed", "resolved", "completed"}
    for ji in jira_issues:
        key = (getattr(ji, "issue_key", None) or "").strip()
        if not key:
            continue
        ukey = key.upper()
        existing = merged_by_key.get(ukey)
        sprint_name = getattr(ji, "sprint_name", None)
        story_points = getattr(ji, "story_points", None)
        if existing is not None:
            if sprint_name and not existing["sprint_name"]:
                existing["sprint_name"] = sprint_name
            if story_points is not None and existing["story_points"] is None:
                existing["story_points"] = story_points
            if not existing["description"] and getattr(ji, "description", None):
                existing["description"] = ji.description
            continue

        status_val = getattr(ji, "status", "Unknown") or "Unknown"
        merged_by_key[ukey] = {
            "issue_key": key,
            "external_id": key,
            "source": "jira",
            "summary": getattr(ji, "summary", "") or "",
            "description": getattr(ji, "description", None),
            "status": status_val,
            "priority": getattr(ji, "priority", None),
            "issue_type": getattr(ji, "issue_type", None),
            "url": None,
            "assignee": getattr(ji, "assignee", None),
            "reporter": getattr(ji, "reporter", None),
            "sprint_name": sprint_name,
            "story_points": story_points,
            "is_closed": status_val.strip().lower() in done_statuses,
            "created_at": (
                _ensure_utc(ji.created_at).isoformat()
                if getattr(ji, "created_at", None)
                else None
            ),
            "updated_at": (
                _ensure_utc(ji.updated_at).isoformat()
                if getattr(ji, "updated_at", None)
                else None
            ),
            "linked_commits": commits_by_issue.get(ukey, []),
            "linked_prs": prs_by_issue.get(ukey, []),
        }

    return sorted(
        merged_by_key.values(),
        key=lambda item: (
            1 if item["is_closed"] else 0,
            item["updated_at"] or item["created_at"] or "",
        ),
        reverse=False,
    )


def _assemble_files_and_dirs(
    commits_catalog: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Build complete per-file and top-level directory indexes across all commits."""
    clean_stats: dict[str, dict[str, Any]] = {}
    noise_stats: dict[str, dict[str, Any]] = {}
    dir_stats: dict[str, dict[str, Any]] = {}

    def _record_file(
        bucket: dict[str, dict[str, Any]],
        path: str,
        commit_entry: dict[str, Any],
        is_clean: bool,
    ) -> None:
        entry = bucket.get(path)
        if entry is None:
            entry = {
                "path": path,
                "basename": path.rsplit("/", 1)[-1],
                "modifications": 0,
                "total_additions": 0,
                "total_deletions": 0,
                "contributors": set(),
                "themes": set(),
                "last_modified_at": commit_entry["committed_at"],
                "recent_commits": [],
            }
            bucket[path] = entry

        entry["modifications"] += 1
        entry["total_additions"] += int(commit_entry.get("additions") or 0)
        entry["total_deletions"] += int(commit_entry.get("deletions") or 0)
        if commit_entry.get("author_name"):
            entry["contributors"].add(commit_entry["author_name"])
        if commit_entry.get("theme_id") and commit_entry["theme_id"] != "other":
            entry["themes"].add(commit_entry["theme_label"])
        if commit_entry["committed_at"] > entry["last_modified_at"]:
            entry["last_modified_at"] = commit_entry["committed_at"]
        if len(entry["recent_commits"]) < 6:
            entry["recent_commits"].append(
                {
                    "sha": commit_entry["short_sha"],
                    "full_sha": commit_entry["sha"],
                    "first_line": commit_entry["first_line"],
                    "author_name": commit_entry["author_name"],
                    "committed_at": commit_entry["committed_at"],
                }
            )

        if is_clean:
            top_dir = path.split("/", 1)[0] if "/" in path else "(root)"
            d_entry = dir_stats.get(top_dir)
            if d_entry is None:
                d_entry = {"directory": top_dir, "files": set(), "commit_shas": set(), "contributors": set()}
                dir_stats[top_dir] = d_entry
            d_entry["files"].add(path)
            d_entry["commit_shas"].add(commit_entry["sha"])
            if commit_entry.get("author_name"):
                d_entry["contributors"].add(commit_entry["author_name"])

    for c in commits_catalog:
        for fp in c.get("clean_files", []):
            _record_file(clean_stats, fp, c, True)
        for fp in c.get("noise_files", []):
            _record_file(noise_stats, fp, c, False)

    def _finalize(bucket: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for item in bucket.values():
            out.append(
                {
                    "path": item["path"],
                    "basename": item["basename"],
                    "modifications": item["modifications"],
                    "total_additions": item["total_additions"],
                    "total_deletions": item["total_deletions"],
                    "contributors": sorted(item["contributors"]),
                    "themes": sorted(item["themes"]),
                    "last_modified_at": item["last_modified_at"],
                    "recent_commits": item["recent_commits"],
                }
            )
        out.sort(key=lambda x: (-x["modifications"], x["path"].casefold()))
        return out

    dirs_out = [
        {
            "directory": d["directory"],
            "file_count": len(d["files"]),
            "commit_count": len(d["commit_shas"]),
            "contributors": sorted(d["contributors"]),
        }
        for d in dir_stats.values()
    ]
    dirs_out.sort(key=lambda x: (-x["commit_count"], -x["file_count"], x["directory"].casefold()))

    return _finalize(clean_stats), _finalize(noise_stats), dirs_out


def _compute_coupling_and_subsystem_risks(
    commits_catalog: list[dict[str, Any]],
    files_catalog: list[dict[str, Any]],
    directory_summary: list[dict[str, Any]],
    issues_catalog: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compute file co-change coupling graph and subsystem bus-factor / churn / test risks."""
    pair_counts: Counter[tuple[str, str]] = Counter()
    for c in commits_catalog:
        files = sorted(set(c.get("clean_files", [])))
        if 2 <= len(files) <= 45:
            for a, b in combinations(files, 2):
                pair_counts[(a, b)] += 1

    cochange_by_file: dict[str, list[dict[str, Any]]] = defaultdict(list)
    top_pairs: list[dict[str, Any]] = []
    for (fa, fb), cnt in pair_counts.most_common(250):
        if cnt < 2 and len(top_pairs) >= 12:
            continue
        cochange_by_file[fa].append({"file": fb, "shared_commits": cnt})
        cochange_by_file[fb].append({"file": fa, "shared_commits": cnt})
        if len(top_pairs) < 20:
            top_pairs.append({"file_a": fa, "file_b": fb, "shared_commits": cnt})

    for fp in list(cochange_by_file.keys()):
        cochange_by_file[fp].sort(key=lambda x: (-x["shared_commits"], x["file"]))

    files_by_dir: dict[str, list[str]] = defaultdict(list)
    for f in files_catalog:
        d = f["path"].split("/", 1)[0] if "/" in f["path"] else "(root)"
        files_by_dir[d].append(f["path"])

    direct_commits_by_dir: Counter[str] = Counter()
    tests_present_in_repo = any(
        "test" in f["path"].lower() or f["path"].lower().endswith(("_test.go", ".spec.ts", ".spec.js", ".test.ts", ".test.js"))
        for f in files_catalog
    )
    test_commits_by_dir: Counter[str] = Counter()
    for c in commits_catalog:
        c_files = c.get("clean_files", [])
        has_test_file = any("test" in fp.lower() or "spec" in fp.lower() for fp in c_files)
        dirs_touched = {fp.split("/", 1)[0] if "/" in fp else "(root)" for fp in c_files}
        for d in dirs_touched:
            if c.get("on_default_branch") and not c.get("linked_pr_numbers"):
                direct_commits_by_dir[d] += 1
            if has_test_file:
                test_commits_by_dir[d] += 1

    open_issues = [i for i in issues_catalog if not i["is_closed"]]
    subsystem_risks: list[dict[str, Any]] = []
    for d_info in directory_summary:
        d_name = d_info["directory"]
        contribs = d_info.get("contributors", [])
        solo = len(contribs) == 1
        d_low = d_name.lower()
        open_refs = sum(
            1
            for iss in open_issues
            if d_name != "(root)" and d_low in f"{iss['summary']} {iss.get('description') or ''}".lower()
        )
        has_dir_tests = (
            "test" in d_low
            or test_commits_by_dir[d_name] > 0
            or any("test" in fp.lower() for fp in files_by_dir.get(d_name, []))
        )
        direct_cnt = direct_commits_by_dir[d_name]
        reasons: list[str] = []
        score = 0
        if solo and d_info["commit_count"] >= 3:
            reasons.append(f"single owner ({contribs[0]})")
            score += 2
        if d_info["commit_count"] >= 10:
            reasons.append(f"high churn ({d_info['commit_count']} commits)")
            score += 1
        if direct_cnt >= 3:
            reasons.append(f"{direct_cnt} direct pushes without PR")
            score += 1
        if open_refs > 0:
            reasons.append(f"{open_refs} open issue mention(s)")
            score += 2
        if not has_dir_tests and d_name != "(root)" and d_info["commit_count"] >= 4 and not tests_present_in_repo:
            reasons.append("no tracked tests")
            score += 1

        level = "High" if score >= 4 else ("Medium" if score >= 2 else "Low")
        subsystem_risks.append(
            {
                "directory": d_name,
                "file_count": d_info["file_count"],
                "commit_count": d_info["commit_count"],
                "contributors": contribs,
                "solo_owner": solo,
                "direct_commits": direct_cnt,
                "has_tests": has_dir_tests,
                "open_issues": open_refs,
                "risk_level": level,
                "risk_score": score,
                "reason": ", ".join(reasons) if reasons else "balanced coverage",
            }
        )
    subsystem_risks.sort(key=lambda x: (-x["risk_score"], -x["commit_count"], x["directory"]))

    return {
        "top_pairs": top_pairs,
        "cochange_by_file": dict(cochange_by_file),
        "subsystem_risks": subsystem_risks[:15],
        "tests_present_in_repo": tests_present_in_repo,
    }


def _build_project_collaborations(
    people: dict[str, Any],
    files_catalog: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Compute strictly per-project developer collaboration pairs from shared themes and files."""
    pair_weights: dict[tuple[str, str], dict[str, Any]] = {}

    def _add_pair(a: str, b: str, theme_or_file: str, kind: str) -> None:
        if not a or not b or a == b:
            return
        pair = (a, b) if a <= b else (b, a)
        entry = pair_weights.get(pair)
        if entry is None:
            entry = {"dev1": pair[0], "dev2": pair[1], "shared_themes": set(), "shared_files": set()}
            pair_weights[pair] = entry
        if kind == "theme":
            entry["shared_themes"].add(theme_or_file)
        else:
            entry["shared_files"].add(theme_or_file)

    for area in people.get("who_knows_what", []):
        names = [p["name"] for p in area.get("people", [])]
        for i in range(len(names)):
            for j in range(i + 1, len(names)):
                _add_pair(names[i], names[j], area["label"], "theme")

    for f in files_catalog:
        contribs = f.get("contributors", [])
        if 2 <= len(contribs) <= 8:
            for i in range(len(contribs)):
                for j in range(i + 1, len(contribs)):
                    _add_pair(contribs[i], contribs[j], f["path"], "file")

    out = []
    for entry in pair_weights.values():
        weight = len(entry["shared_themes"]) * 2 + len(entry["shared_files"])
        out.append(
            {
                "dev1": entry["dev1"],
                "dev2": entry["dev2"],
                "collaborations": weight,
                "shared_themes": sorted(entry["shared_themes"]),
                "shared_files": sorted(entry["shared_files"])[:5],
            }
        )
    out.sort(key=lambda x: (-x["collaborations"], x["dev1"].casefold(), x["dev2"].casefold()))
    return out


def assemble_project_intelligence(
    *,
    project: Any,
    commits: list[Any],
    prs: list[Any],
    issues: list[Any],
    jira_issues: list[Any] | None = None,
    identity_matches: list[Any] | None = None,
    cached_theme_labels: dict[str, dict[str, str]] | None = None,
    ai_model_used: str | None = None,
    decisions: list[Any] | None = None,
    latest_graph_job: Any | None = None,
    live_github: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """
    Build the complete unified intelligence snapshot for one project cleanly in memory.
    Used both at runtime by Copilot and directly in deterministic unit tests.
    """
    ref_now = _ensure_utc(now or datetime.now(timezone.utc))
    unique_commits = dedup_commits(commits)
    jira_rows = list(jira_issues or [])
    project_id = str(getattr(project, "id", ""))
    project_name = getattr(project, "name", "Project")
    github_repo = getattr(project, "github_repo_full_name", None)
    default_branch = getattr(project, "default_branch", None)
    jira_key = getattr(project, "jira_project_key", None)
    synced_at = getattr(project, "synced_at", None)

    identities = resolve_contributor_identities(
        unique_commits, prs, matches=identity_matches, now=ref_now
    )
    commit_timeline = build_commit_timeline(unique_commits, now=ref_now)
    last_activity_at = max(
        (_ensure_utc(c.committed_at) for c in unique_commits), default=None
    )
    for pr in prs:
        pr_dt = _ensure_utc(pr.merged_at or pr.updated_at or pr.created_at)
        if last_activity_at is None or pr_dt > last_activity_at:
            last_activity_at = pr_dt

    overview_text = build_overview_summary(
        project_name=project_name,
        commits=unique_commits,
        prs=prs,
        issues=issues,
        active_30d_count=len(identities["active_contributors_30d"]),
        all_time_contributors_count=identities["all_time_count"],
        last_activity_at=last_activity_at,
        now=ref_now,
    )

    timeline = build_project_timeline(
        project_id=project_id,
        project_name=project_name,
        github_repo=github_repo,
        commits=unique_commits,
        prs=prs,
        issues=issues,
        identity_matches=identity_matches,
        cached_theme_labels=cached_theme_labels,
        ai_model_used=ai_model_used,
        now=ref_now,
        identities=identities,
    )
    people = build_project_people(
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
        timeline=timeline,
    )
    health = build_github_health(
        project_id=project_id,
        project_name=project_name,
        github_repo=github_repo,
        default_branch=default_branch,
        commits=unique_commits,
        prs=prs,
        live_github=live_github,
        now=ref_now,
    )
    next_steps = build_next_steps(
        project_id=project_id,
        project_name=project_name,
        github_repo=github_repo,
        project_synced_at=synced_at,
        health=health,
        people=people,
        timeline=timeline,
        prs=prs,
        issues=issues,
        decisions=decisions,
        now=ref_now,
    )
    explorer_graph = build_project_graph_explorer(
        project_id=project_id,
        project_name=project_name,
        github_repo=github_repo,
        default_branch=health.get("default_branch") or default_branch,
        commits=unique_commits,
        prs=prs,
        issues=issues,
        identity_matches=identity_matches,
        cached_theme_labels=cached_theme_labels,
        now=ref_now,
        identities=identities,
        timeline=timeline,
    )

    timeline_commit_by_sha: dict[str, tuple[dict[str, Any], str, str]] = {}
    for item in timeline.get("items", []):
        if item.get("kind") != "period":
            continue
        for card in item.get("themes", []):
            for tc in card.get("commits", []):
                timeline_commit_by_sha[tc["sha"]] = (tc, card["theme_id"], card["label"])

    commits_catalog: list[dict[str, Any]] = []
    commit_count_by_person: Counter[str] = Counter()

    for c in unique_commits:
        raw_files, files_fetched = parse_changed_files(getattr(c, "changed_files", None))
        clean_files, noise_files = split_clean_and_noise_files(raw_files)
        t_info = timeline_commit_by_sha.get(c.sha)
        if t_info:
            tc, theme_id, theme_label = t_info
            author_id = tc["author_id"]
            author_name = tc["author_name"]
            author_login = tc["author_login"]
            linked_prs = tc.get("linked_pr_numbers", [])
            linked_issues = tc.get("linked_issue_keys", [])
            first_line = tc["first_line"]
            github_url = tc.get("github_url")
        else:
            author_name = (getattr(c, "author_name", None) or "Unknown").strip()
            author_login = (
                getattr(c, "author_login", None)
                or extract_github_noreply_login(getattr(c, "author_email", None))
            )
            author_id = f"login:{author_login}" if author_login else f"name:{author_name.lower()}"
            theme_id = "other"
            theme_label = "Other"
            linked_prs = []
            linked_issues = []
            first_line = (c.message or "").strip().splitlines()[0] if (c.message or "").strip() else ""
            github_url = f"https://github.com/{github_repo}/commit/{c.sha}" if github_repo else None

        commit_count_by_person[author_id] += 1
        commits_catalog.append(
            {
                "sha": c.sha,
                "short_sha": c.sha[:7],
                "message": (c.message or "").strip(),
                "first_line": first_line,
                "committed_at": _ensure_utc(c.committed_at).isoformat(),
                "committed_date": _ensure_utc(c.committed_at).date().isoformat(),
                "author_id": author_id,
                "author_name": author_name,
                "author_login": author_login,
                "author_email": getattr(c, "author_email", "") or "",
                "branch": getattr(c, "branch", None),
                "on_default_branch": getattr(c, "on_default_branch", None),
                "additions": int(getattr(c, "additions", 0) or 0),
                "deletions": int(getattr(c, "deletions", 0) or 0),
                "clean_files": clean_files,
                "noise_files": noise_files,
                "all_files": raw_files,
                "files_fetched": files_fetched,
                "theme_id": theme_id,
                "theme_label": theme_label,
                "linked_pr_numbers": linked_prs,
                "linked_issue_keys": linked_issues,
                "is_vague": is_vague_message(c.message),
                "github_url": github_url,
            }
        )

    commits_by_sha = {c["sha"]: c for c in commits_catalog}
    commits_by_pr_number: dict[int, list[str]] = defaultdict(list)
    for c_cat in commits_catalog:
        for pr_num in c_cat.get("linked_pr_numbers", []):
            commits_by_pr_number[int(pr_num)].append(c_cat["sha"])

    person_by_handle: dict[str, dict[str, Any]] = {}
    for p in identities["all_contributors"]:
        if p.get("github_login"):
            person_by_handle[p["github_login"].lower()] = p
        person_by_handle[p["name"].strip().lower()] = p
        for al in p.get("aliases", []):
            person_by_handle[al.strip().lower()] = p

    prs_catalog: list[dict[str, Any]] = []
    for pr in sorted(
        prs,
        key=lambda x: _ensure_utc(x.merged_at or x.updated_at or x.created_at),
        reverse=True,
    ):
        raw_author = (getattr(pr, "author", None) or "").strip()
        resolved_p = person_by_handle.get(raw_author.lower())
        pr_shas: list[str] = []
        pr_shas_seen: set[str] = set()
        if getattr(pr, "commit_shas", None):
            try:
                parsed_shas = json.loads(pr.commit_shas)
                if isinstance(parsed_shas, list):
                    for s in parsed_shas:
                        ss = str(s)
                        if ss and ss not in pr_shas_seen:
                            pr_shas_seen.add(ss)
                            pr_shas.append(ss)
            except Exception:
                pass
        if getattr(pr, "merge_commit_sha", None) and pr.merge_commit_sha not in pr_shas_seen:
            pr_shas_seen.add(pr.merge_commit_sha)
            pr_shas.append(pr.merge_commit_sha)

        for sha in commits_by_pr_number.get(pr.number, ()):
            if sha not in pr_shas_seen:
                pr_shas_seen.add(sha)
                pr_shas.append(sha)

        pr_files: list[str] = []
        seen_files: set[str] = set()
        pr_themes: list[str] = []
        seen_themes: set[str] = set()
        for sha in pr_shas:
            c_cat = commits_by_sha.get(sha)
            if c_cat:
                if c_cat["theme_id"] != "other" and c_cat["theme_label"] not in seen_themes:
                    seen_themes.add(c_cat["theme_label"])
                    pr_themes.append(c_cat["theme_label"])
                for fp in c_cat["clean_files"]:
                    if fp not in seen_files:
                        seen_files.add(fp)
                        pr_files.append(fp)

        pr_text = f"{pr.title or ''} {getattr(pr, 'body', '') or ''} {getattr(pr, 'head_branch', '') or ''}"
        linked_issue_keys = sorted(
            {m.upper() for m in JIRA_KEY_RE.findall(pr_text)}
            | {f"#{n}" for n in HASH_NUM_RE.findall(f"{pr.title or ''} {getattr(pr, 'body', '') or ''}") if int(n) != pr.number}
        )

        prs_catalog.append(
            {
                "number": pr.number,
                "title": pr.title,
                "body": (getattr(pr, "body", None) or "").strip() or None,
                "state": pr.state,
                "author_raw": raw_author,
                "author_name": resolved_p["name"] if resolved_p else raw_author,
                "author_login": resolved_p.get("github_login") if resolved_p else (raw_author.lower() or None),
                "base_branch": pr.base_branch,
                "head_branch": pr.head_branch,
                "review_count": int(getattr(pr, "review_count", 0) or 0),
                "created_at": _ensure_utc(pr.created_at).isoformat(),
                "updated_at": _ensure_utc(pr.updated_at).isoformat(),
                "merged_at": _ensure_utc(pr.merged_at).isoformat() if getattr(pr, "merged_at", None) else None,
                "commit_shas": [s[:7] for s in pr_shas],
                "changed_files": pr_files,
                "themes": pr_themes,
                "linked_issue_keys": linked_issue_keys,
                "url": f"https://github.com/{github_repo}/pull/{pr.number}" if github_repo else None,
            }
        )

    issues_catalog = _build_unified_issues(issues, jira_rows, commits_catalog, prs_catalog)
    files_catalog, noise_files_catalog, directory_summary = _assemble_files_and_dirs(commits_catalog)
    coupling = _compute_coupling_and_subsystem_risks(
        commits_catalog, files_catalog, directory_summary, issues_catalog
    )
    collaborations = _build_project_collaborations(people, files_catalog)

    branch_counts: Counter[str] = Counter()
    for c in unique_commits:
        if getattr(c, "branch", None):
            branch_counts[c.branch] += 1
    active_branches = [{"name": b, "commits": cnt} for b, cnt in branch_counts.most_common(10)]

    cutoff_7d = ref_now - timedelta(days=7)
    commits_7d = sum(1 for c in unique_commits if _ensure_utc(c.committed_at) >= cutoff_7d)
    open_prs_count = sum(1 for pr in prs_catalog if pr["state"] == "open")
    merged_prs_count = sum(1 for pr in prs_catalog if pr["state"] == "merged")
    closed_prs_count = sum(1 for pr in prs_catalog if pr["state"] == "closed")
    open_issues_count = sum(1 for i in issues_catalog if not i["is_closed"])
    closed_issues_count = sum(1 for i in issues_catalog if i["is_closed"])

    nodes_by_id = {n["id"]: n for n in explorer_graph.get("nodes", [])}
    neighbors_by_node: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for edge in explorer_graph.get("edges", []):
        src = nodes_by_id.get(edge["source"])
        tgt = nodes_by_id.get(edge["target"])
        if src and tgt:
            neighbors_by_node[edge["source"]].append(
                {
                    "direction": "outgoing",
                    "relationship": edge.get("label") or edge["type"],
                    "neighbor_id": tgt["id"],
                    "neighbor_type": tgt["type"],
                    "neighbor_label": tgt["label"],
                    "url": tgt.get("url"),
                }
            )
            neighbors_by_node[edge["target"]].append(
                {
                    "direction": "incoming",
                    "relationship": edge.get("label") or edge["type"],
                    "neighbor_id": src["id"],
                    "neighbor_type": src["type"],
                    "neighbor_label": src["label"],
                    "url": src.get("url"),
                }
            )

    build_job_info = None
    if latest_graph_job is not None:
        parsed_stats = None
        if getattr(latest_graph_job, "stats", None):
            try:
                parsed_stats = json.loads(latest_graph_job.stats)
            except Exception:
                parsed_stats = None
        build_job_info = {
            "status": getattr(latest_graph_job, "status", None),
            "stage": getattr(latest_graph_job, "stage", None),
            "message": getattr(latest_graph_job, "message", None),
            "stats": parsed_stats,
        }

    return {
        "generated_at": ref_now.isoformat(),
        "project": {
            "id": project_id,
            "name": project_name,
            "description": getattr(project, "description", None),
            "github_repo": github_repo,
            "default_branch": health.get("default_branch") or default_branch,
            "jira_project_key": jira_key,
            "synced_at": _ensure_utc(synced_at).isoformat() if synced_at else None,
            "created_at": (
                _ensure_utc(project.created_at).isoformat()
                if getattr(project, "created_at", None)
                else None
            ),
        },
        "overview": {
            "summary": overview_text["summary"],
            "total_commits": len(unique_commits),
            "commits_last_7d": commits_7d,
            "recent_commits_30d": overview_text["recent_commits_30d"],
            "previous_commits_30d": overview_text["previous_commits_30d"],
            "days_since_last_activity": overview_text["days_since_last_activity"],
            "last_activity_at": last_activity_at.isoformat() if last_activity_at else None,
            "active_30d_count": len(identities["active_contributors_30d"]),
            "all_time_contributors_count": identities["all_time_count"],
            "merged_identities_count": identities["merged_count"],
            "total_prs": len(prs_catalog),
            "open_prs": open_prs_count,
            "merged_prs": merged_prs_count,
            "closed_prs": closed_prs_count,
            "total_issues": len(issues_catalog),
            "open_issues": open_issues_count,
            "closed_issues": closed_issues_count,
            "timeline_granularity": commit_timeline["granularity"],
            "recent_buckets": commit_timeline["buckets"][-12:],
            "all_buckets": commit_timeline["buckets"],
            "active_branches": active_branches,
        },
        "identities": identities,
        "commit_count_by_person": dict(commit_count_by_person),
        "timeline": timeline,
        "people": people,
        "health": health,
        "next_steps": next_steps,
        "explorer_graph": explorer_graph,
        "graph_neighbors": dict(neighbors_by_node),
        "commits_catalog": commits_catalog,
        "prs_catalog": prs_catalog,
        "issues_catalog": issues_catalog,
        "files_catalog": files_catalog,
        "noise_files_catalog": noise_files_catalog,
        "directory_summary": directory_summary,
        "coupling": coupling,
        "collaborations": collaborations,
        "build_job": build_job_info,
    }


async def load_and_build_project_intelligence(
    db: AsyncSession,
    project: Project,
    *,
    workspace_id: Any = None,
    include_live_github: bool = True,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Load all persisted records for `project` sequentially on AsyncSession and assemble intelligence."""
    pid = project.id

    commits = (
        await db.execute(
            select(Commit)
            .where(Commit.project_id == pid)
            .order_by(Commit.committed_at.desc())
        )
    ).scalars().all()
    prs = (
        await db.execute(select(PullRequest).where(PullRequest.project_id == pid))
    ).scalars().all()
    issues = (
        await db.execute(select(Issue).where(Issue.project_id == pid))
    ).scalars().all()
    jira_issues = (
        await db.execute(select(JiraIssue).where(JiraIssue.project_id == pid))
    ).scalars().all()
    identity_matches = (
        await db.execute(
            select(ContributorIdentityMatch).where(
                ContributorIdentityMatch.project_id == pid
            )
        )
    ).scalars().all()
    decisions = (
        await db.execute(
            select(NextStepDecision).where(NextStepDecision.project_id == pid)
        )
    ).scalars().all()
    latest_job = (
        await db.execute(
            select(GraphBuildJob)
            .where(GraphBuildJob.project_id == pid)
            .order_by(GraphBuildJob.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    unique_commits = dedup_commits(list(commits))
    cached_labels: dict[str, dict[str, str]] | None = None
    ai_model_used: str | None = None
    if unique_commits or prs or issues:
        try:
            fp = compute_timeline_fingerprint(unique_commits, list(prs), list(issues))
            cached_row = (
                await db.execute(
                    select(ProjectTimelineCache).where(
                        ProjectTimelineCache.project_id == pid,
                        ProjectTimelineCache.fingerprint == fp,
                    )
                )
            ).scalar_one_or_none()
            if cached_row and getattr(cached_row, "theme_labels_json", None):
                cached_labels = json.loads(cached_row.theme_labels_json)
                ai_model_used = getattr(cached_row, "model_used", None)
        except Exception as exc:
            logger.debug("Skipping timeline cache read in copilot: %s", exc)

    commit_files_sig = sum(1 for c in unique_commits if c.changed_files)
    pr_review_sig = sum(int(getattr(pr, "review_count", 0) or 0) for pr in prs)
    identity_sig = tuple(
        sorted(
            (
                str(getattr(m, "source_key", "")),
                str(getattr(m, "target_key", "")),
                str(getattr(m, "status", "")),
            )
            for m in identity_matches
        )
    )
    decision_sig = tuple(
        sorted(
            (
                str(getattr(d, "suggestion_id", "")),
                str(getattr(d, "status", "")),
            )
            for d in decisions
        )
    )
    job_sig = (
        (
            str(latest_job.id),
            str(latest_job.status),
            latest_job.updated_at.isoformat() if getattr(latest_job, "updated_at", None) else "",
        )
        if latest_job
        else None
    )
    synced_sig = project.synced_at.isoformat() if getattr(project, "synced_at", None) else ""
    state_sig = (
        synced_sig,
        len(unique_commits),
        commit_files_sig,
        len(prs),
        pr_review_sig,
        len(issues),
        len(jira_issues),
        identity_sig,
        decision_sig,
        job_sig,
        ai_model_used or "",
        str(workspace_id or ""),
    )
    cache_key = f"{pid}:{int(bool(include_live_github))}"
    now_mono = time.monotonic()
    if now is None:
        cached_entry = _INTELLIGENCE_CACHE.get(cache_key)
        if (
            cached_entry is not None
            and (now_mono - cached_entry[0]) < _INTELLIGENCE_CACHE_TTL_SEC
            and cached_entry[1] == state_sig
        ):
            _INTELLIGENCE_CACHE.move_to_end(cache_key)
            return cached_entry[2]

    live_github: dict[str, Any] = {}
    if include_live_github and project.github_repo_full_name and workspace_id:
        live_cache_key = f"{pid}:{workspace_id}:{synced_sig}"
        cached_live = _LIVE_GITHUB_CACHE.get(live_cache_key) if now is None else None
        if cached_live is not None and (now_mono - cached_live[0]) < _LIVE_GITHUB_CACHE_TTL_SEC:
            _LIVE_GITHUB_CACHE.move_to_end(live_cache_key)
            live_github = cached_live[1]
        else:
            try:
                from app.api.v1.endpoints.graph import _collect_live_github_health_data

                live_github = await asyncio.wait_for(
                    _collect_live_github_health_data(
                        db, project, workspace_id, list(commits), list(prs)
                    ),
                    timeout=4.5,
                )
                if live_github and not any(
                    "timed out" in str(n).lower() for n in live_github.get("missing_notes", [])
                ):
                    _LIVE_GITHUB_CACHE[live_cache_key] = (time.monotonic(), live_github)
                    while len(_LIVE_GITHUB_CACHE) > _INTELLIGENCE_CACHE_MAX * 2:
                        _LIVE_GITHUB_CACHE.popitem(last=False)
            except Exception as exc:
                logger.warning("Copilot live GitHub health probe skipped (%s): %s", project.name, exc)
                live_github = {
                    "missing_notes": [
                        "Live GitHub API check timed out or failed; showing offline synced telemetry."
                    ]
                }

    assembled = assemble_project_intelligence(
        project=project,
        commits=unique_commits,
        prs=list(prs),
        issues=list(issues),
        jira_issues=list(jira_issues),
        identity_matches=list(identity_matches),
        cached_theme_labels=cached_labels,
        ai_model_used=ai_model_used,
        decisions=list(decisions),
        latest_graph_job=latest_job,
        live_github=live_github,
        now=now,
    )
    if now is None:
        _INTELLIGENCE_CACHE[cache_key] = (time.monotonic(), state_sig, assembled)
        while len(_INTELLIGENCE_CACHE) > _INTELLIGENCE_CACHE_MAX:
            _INTELLIGENCE_CACHE.popitem(last=False)
    return assembled


def _extract_followup_entity_hint(
    query: str,
    history: list[Any] | None,
) -> str:
    """Resolve pronoun/follow-up references from prior user turns without scraping broad project queries."""
    if not history or not FOLLOWUP_CUES_RE.search(query):
        return ""
    if PROJECT_REFERENTIAL_PHRASE_RE.search(query):
        return ""
    # Only carry forward user-supplied entity references and crisp entity tags from last assistant turn
    recent_texts: list[str] = []
    for msg in history[-4:]:
        role = getattr(msg, "role", None) or (msg.get("role") if isinstance(msg, dict) else "user")
        content = getattr(msg, "content", None) or (msg.get("content") if isinstance(msg, dict) else "")
        if not content:
            continue
        if role == "user":
            recent_texts.append(content)
        else:
            # Take only the opening sentence of assistant response so tables/lists don't pollute entity lookup
            first_line = content.strip().splitlines()[0][:180]
            if first_line:
                recent_texts.append(first_line)
    return "\n".join(recent_texts)


def _parse_date_filters(
    query: str,
    now: datetime,
) -> dict[str, Any] | None:
    """Extract explicit month/year or relative date window requested by user."""
    q_lower = query.lower()

    if any(p in q_lower for p in ["last 7 days", "past 7 days", "past week", "last week", "this week"]):
        start = (now - timedelta(days=7)).date().isoformat()
        return {"label": "Last 7 days", "start": start, "end": now.date().isoformat()}

    if any(p in q_lower for p in ["last 30 days", "past 30 days", "last month", "past month", "recent month"]):
        start = (now - timedelta(days=30)).date().isoformat()
        return {"label": "Last 30 days", "start": start, "end": now.date().isoformat()}

    if "last 90 days" in q_lower or "past 3 months" in q_lower:
        start = (now - timedelta(days=90)).date().isoformat()
        return {"label": "Last 90 days", "start": start, "end": now.date().isoformat()}

    ym_match = YEAR_MONTH_RE.search(q_lower)
    if ym_match:
        year = int(ym_match.group(1))
        month = int(ym_match.group(2))
        last_day = calendar.monthrange(year, month)[1]
        return {
            "label": datetime(year, month, 1, tzinfo=timezone.utc).strftime("%B %Y"),
            "start": f"{year:04d}-{month:02d}-01",
            "end": f"{year:04d}-{month:02d}-{last_day:02d}",
            "year": year,
            "month": month,
        }

    my_match = MONTH_YEAR_RE.search(q_lower)
    if my_match:
        m_name = my_match.group(1).lower()
        year = int(my_match.group(2)) if my_match.group(2) else None
        month = MONTH_NAME_TO_NUM.get(m_name)
        if month:
            return {
                "label": calendar.month_name[month] + (f" {year}" if year else ""),
                "month": month,
                "year": year,
            }

    year_only = re.search(r"\b(in|during|from)\s+(20\d{2})\b", q_lower)
    if year_only:
        y = int(year_only.group(2))
        return {"label": str(y), "start": f"{y}-01-01", "end": f"{y}-12-31", "year": y}

    return None


def retrieve_query_context(
    intelligence: dict[str, Any],
    query: str,
    conversation_history: list[Any] | None = None,
) -> dict[str, Any]:
    """
    Search all unified project catalogs for entities, dates, files, themes, people,
    health checks, next steps, and explorer neighbors relevant to `query`.
    """
    q_raw = (query or "").strip()
    q = _normalize_query_typos(q_raw)
    q_lower = q.lower()
    ref_now = _ensure_utc(datetime.fromisoformat(intelligence["generated_at"]))
    followup_hint = _extract_followup_entity_hint(q, conversation_history)
    combined_search_text = f"{q}\n{followup_hint}" if followup_hint else q
    combined_lower = combined_search_text.lower()
    query_tokens = _tokenize_query(q)
    combined_tokens = _tokenize_query(combined_search_text)

    commits_cat = intelligence["commits_catalog"]
    prs_cat = intelligence["prs_catalog"]
    issues_cat = intelligence["issues_catalog"]
    files_cat = intelligence["files_catalog"]
    noise_files_cat = intelligence["noise_files_catalog"]
    people_cards = (
        intelligence["people"]["active_people"]
        + intelligence["people"]["earlier_people"]
    )
    who_knows = intelligence["people"]["who_knows_what"]
    themes_summary = intelligence["timeline"]["themes_summary"]
    health_cards = intelligence["health"]["cards"]
    neighbors_map = intelligence.get("graph_neighbors", {})

    # 1. Exact Commit SHA matches + superlatives
    matched_commits: list[dict[str, Any]] = []
    seen_shas: set[str] = set()
    for source_text in (q, followup_hint):
        if not source_text:
            continue
        for sha_tok in SHA_TOKEN_RE.findall(source_text):
            low = sha_tok.lower()
            for c in commits_cat:
                if c["sha"].lower().startswith(low) and c["sha"] not in seen_shas:
                    seen_shas.add(c["sha"])
                    matched_commits.append(c)
        if matched_commits:
            break

    if commits_cat:
        if any(w in q_lower for w in ["initial commit", "first commit", "earliest commit", "oldest commit"]):
            c = commits_cat[-1]
            if c["sha"] not in seen_shas:
                seen_shas.add(c["sha"])
                matched_commits.append(c)
        if any(w in q_lower for w in ["latest commit", "last commit", "newest commit", "most recent commit"]):
            c = commits_cat[0]
            if c["sha"] not in seen_shas:
                seen_shas.add(c["sha"])
                matched_commits.append(c)
        if any(w in q_lower for w in ["largest commit", "biggest commit"]):
            largest = max(commits_cat, key=lambda c: c["additions"] + c["deletions"])
            if largest["sha"] not in seen_shas:
                seen_shas.add(largest["sha"])
                matched_commits.append(largest)

    # 2. Pull Request matches (explicit `PR #N` or standalone `#N` matching PRs)
    matched_prs: list[dict[str, Any]] = []
    seen_pr_nums: set[int] = set()
    pr_by_num = {pr["number"]: pr for pr in prs_cat}
    for pr_num_s in PR_EXPLICIT_RE.findall(q):
        num = int(pr_num_s)
        if num in pr_by_num and num not in seen_pr_nums:
            seen_pr_nums.add(num)
            matched_prs.append(pr_by_num[num])
    if not matched_prs and followup_hint:
        for pr_num_s in PR_EXPLICIT_RE.findall(followup_hint):
            num = int(pr_num_s)
            if num in pr_by_num and num not in seen_pr_nums:
                seen_pr_nums.add(num)
                matched_prs.append(pr_by_num[num])
    for hash_num_s in HASH_NUM_RE.findall(q):
        num = int(hash_num_s)
        if not ISSUE_EXPLICIT_RE.search(q) and num in pr_by_num and num not in seen_pr_nums:
            seen_pr_nums.add(num)
            matched_prs.append(pr_by_num[num])

    # 3. Issue matches (explicit `PROJ-1` / `issue #N` / `#N` across BOTH open & closed!)
    matched_issues: list[dict[str, Any]] = []
    seen_issue_keys: set[str] = set()
    issues_by_ukey = {i["issue_key"].upper(): i for i in issues_cat}

    def _match_issues_in_text(text: str) -> None:
        for jk in JIRA_KEY_RE.findall(text):
            iss = issues_by_ukey.get(jk.upper())
            if iss and iss["issue_key"] not in seen_issue_keys:
                seen_issue_keys.add(iss["issue_key"])
                matched_issues.append(iss)
        for inum in ISSUE_EXPLICIT_RE.findall(text):
            for candidate_key in (f"#{inum}", inum):
                iss = issues_by_ukey.get(candidate_key.upper())
                if iss and iss["issue_key"] not in seen_issue_keys:
                    seen_issue_keys.add(iss["issue_key"])
                    matched_issues.append(iss)
        for hnum in HASH_NUM_RE.findall(text):
            if not PR_EXPLICIT_RE.search(text):
                iss = issues_by_ukey.get(f"#{hnum}")
                if iss and iss["issue_key"] not in seen_issue_keys:
                    seen_issue_keys.add(iss["issue_key"])
                    matched_issues.append(iss)
        t_low = text.lower()
        for sp_name in sorted(
            {i["sprint_name"] for i in issues_cat if i.get("sprint_name")},
            key=len,
            reverse=True,
        ):
            sp_low = sp_name.strip().lower()
            candidates = [sp_low]
            if sp_low.startswith("release ") and len(sp_low.removeprefix("release ").strip()) >= 3:
                candidates.append(sp_low.removeprefix("release ").strip())
            if any(
                re.search(rf"(?<![a-z0-9.]){re.escape(cand)}(?![a-z0-9.])", t_low)
                for cand in candidates
            ):
                sp_issues = [i for i in issues_cat if (i.get("sprint_name") or "").lower() == sp_low]
                sp_issues.sort(key=lambda i: (1 if i.get("is_closed") else 0))
                for iss in sp_issues[:12]:
                    if iss["issue_key"] not in seen_issue_keys:
                        seen_issue_keys.add(iss["issue_key"])
                        matched_issues.append(iss)

    _match_issues_in_text(q)
    if not matched_issues and followup_hint:
        _match_issues_in_text(followup_hint)

    # 4. Person matches (name, login, aliases, distinctive non-project tokens >= 4 chars)
    proj_name_tokens = {
        tok
        for tok in re.split(r"[^a-z0-9]+", (intelligence["project"]["name"] or "").lower())
        if len(tok) >= 3
    }
    _person_noise_tokens = {
        "improvements", "improvement", "github", "maintainer", "admin", "team",
        "bot", "dev", "user", "author", "opensource", "official",
        "commit", "commits", "pull", "request", "requests", "issue", "issues",
        "jira", "sprint", "sprints", "file", "files", "branch", "branches",
        "review", "reviews", "health", "timeline", "overview", "project",
        "projects", "repo", "repository", "summary", "metrics", "count",
        "counts", "total", "work", "worked", "working", "progress", "status",
        "history", "change", "changes", "changed", "code", "graph", "node",
        "edge", "next", "step", "steps", "test", "tests", "main", "master",
    } | proj_name_tokens
    matched_people: list[dict[str, Any]] = []
    seen_pids: set[str] = set()
    for p in people_cards:
        names = [p["name"], *p.get("aliases", [])]
        if p.get("github_login"):
            names.append(p["github_login"])
        score = 0
        for alias in names:
            al_low = alias.strip().lower()
            if not al_low or len(al_low) < 2 or al_low in _person_noise_tokens:
                continue
            if re.search(rf"(?<![a-z0-9]){re.escape(al_low)}(?![a-z0-9])", q_lower):
                score = max(score, 10)
            else:
                for tok in re.split(r"[^a-z0-9]+", al_low):
                    if (
                        len(tok) >= 4
                        and tok not in _person_noise_tokens
                        and re.search(rf"\b{re.escape(tok)}\b", q_lower)
                    ):
                        score = max(score, 5)
        if score == 0 and followup_hint:
            for alias in names:
                al_low = alias.strip().lower()
                if len(al_low) >= 4 and al_low in followup_hint.lower():
                    score = max(score, 3)
        if score > 0 and p["id"] not in seen_pids:
            seen_pids.add(p["id"])
            matched_people.append({**p, "_match_score": score})
    matched_people.sort(key=lambda x: -x["_match_score"])

    # 5. Theme matches (whole-word, non-generic tokens; exclude words inside explicit file tokens)
    _theme_generic_words = {
        "module", "service", "feature", "system", "update", "changes", "refactor",
        "support", "fix", "fixes", "add", "added", "docs", "chore", "build",
        "test", "tests", "cleanup", "review", "sync", "link", "data", "page",
        "view", "mode", "api", "app", "new", "pr", "issue", "file", "files",
    }
    explicit_dot_slash = {
        tok.lower().strip("`'\".,:;!?()")
        for tok in re.findall(r"[a-zA-Z0-9_./\\-]{4,}", combined_search_text)
        if "." in tok or "/" in tok
    }
    theme_search_str = q_lower
    for ftok in explicit_dot_slash:
        theme_search_str = theme_search_str.replace(ftok, " ")
    q_theme_words = set(re.findall(r"[a-z0-9]+", theme_search_str))

    scored_theme_hits: list[tuple[tuple[int, int, int], dict[str, Any]]] = []
    seen_tids: set[str] = set()
    for ts in themes_summary:
        tid = ts["id"]
        label = ts["label"]
        t_low = label.lower()
        t_tokens = _tokenize_query(label)
        meaningful_t = [t for t in t_tokens if len(t) >= 3 and t not in _theme_generic_words]
        matched_words = [t for t in t_tokens if t in q_theme_words]
        matched_meaningful = [t for t in meaningful_t if t in q_theme_words]
        exact_phrase = bool(re.search(rf"(?<![a-z0-9]){re.escape(t_low)}(?![a-z0-9])", theme_search_str))
        all_tokens_match = bool(t_tokens) and len(matched_words) == len(t_tokens)
        explicit_other = tid == "other" and ("other" in q_theme_words or "unclassified" in q_theme_words)

        is_hit = bool(
            exact_phrase
            or explicit_other
            or (meaningful_t and all_tokens_match)
            or len(matched_meaningful) >= 2
            or (len(matched_meaningful) == 1 and len(matched_meaningful[0]) >= 4 and (len(meaningful_t) <= 2 or not tid.startswith("pr-")))
        )
        if is_hit and tid not in seen_tids:
            seen_tids.add(tid)
            rank_key = (
                1 if exact_phrase or explicit_other else 0,
                len(matched_meaningful),
                int(ts.get("commit_count") or 0),
            )
            scored_theme_hits.append((rank_key, ts))

    scored_theme_hits.sort(key=lambda pair: pair[0], reverse=True)
    matched_themes: list[dict[str, Any]] = []
    for _, ts in scored_theme_hits[:6]:
        tid = ts["id"]
        label = ts["label"]
        period_occurrences = []
        for item in intelligence["timeline"].get("items", []):
            if item.get("kind") != "period":
                continue
            for card in item.get("themes", []):
                if card["theme_id"] == tid:
                    period_occurrences.append({"period": item["label"], **card})
        wkw = next((w for w in who_knows if w["theme_id"] == tid), None)
        matched_themes.append(
            {
                "theme_id": tid,
                "label": label,
                "commit_count": ts["commit_count"],
                "occurrences": period_occurrences,
                "contributors": wkw["people"] if wkw else [],
                "single_contributor": wkw["single_contributor"] if wkw else False,
            }
        )

    # 6. File / Directory matches across ALL commits
    generic_stem_words = {
        "issue", "issues", "commit", "commits", "graph", "main", "index", "test", "tests",
        "config", "auth", "user", "users", "page", "layout", "utils", "types", "store",
        "model", "models", "route", "routes", "health", "overview", "timeline", "people",
    }
    _explicit_file_path_re = re.compile(
        r"^(?:[a-z0-9_.\-]+/)+[a-z0-9_.\-]+$|^[^/\s]+\.[a-z0-9]{1,8}$",
        re.IGNORECASE,
    )
    matched_files: list[dict[str, Any]] = []
    seen_fpaths: set[str] = set()
    file_like_tokens: list[str] = []
    for raw_tok in re.findall(r"[a-zA-Z0-9_./\\-]{3,}", combined_search_text):
        cleaned_tok = raw_tok.strip("`'\".,:;!?()")
        if len(cleaned_tok) < 3 or cleaned_tok.lower() in STOPWORDS:
            continue
        if (
            "." in cleaned_tok
            or "/" in cleaned_tok
            or "_" in cleaned_tok
            or "-" in cleaned_tok
            or any(ch.isupper() for ch in cleaned_tok[1:])
        ):
            file_like_tokens.append(cleaned_tok)
    for f_entry in files_cat + noise_files_cat:
        path_l = f_entry["path"].lower()
        base_l = f_entry["basename"].lower()
        stem_l = base_l.rsplit(".", 1)[0]
        hit = False
        for ft in file_like_tokens:
            ft_l = ft.lower().strip("`'\".,:;!?()")
            if len(ft_l) < 3:
                continue
            if ft_l == path_l or ft_l == base_l or (ft_l == stem_l and stem_l not in generic_stem_words) or (len(ft_l) >= 5 and ft_l in path_l):
                hit = True
                break
        if not hit:
            for tok in query_tokens:
                if len(tok) >= 5 and tok not in generic_stem_words and (tok == stem_l or tok in base_l.split("_")):
                    hit = True
                    break
        if hit and f_entry["path"] not in seen_fpaths:
            seen_fpaths.add(f_entry["path"])
            matched_files.append(f_entry)
    matched_files = matched_files[:12]

    matched_dirs = [
        d for d in intelligence["directory_summary"]
        if d["directory"] != "(root)"
        and (
            d["directory"].lower() in q_lower
            or any(ft.lower().strip("/") == d["directory"].lower() for ft in file_like_tokens)
        )
    ]

    # 7. Date filter matching
    date_filter = _parse_date_filters(q, ref_now)
    matched_date_commits: list[dict[str, Any]] = []
    matched_periods: list[dict[str, Any]] = []
    if date_filter:
        if "start" in date_filter and "end" in date_filter:
            start_d, end_d = date_filter["start"], date_filter["end"]
            matched_date_commits = [
                c for c in commits_cat if start_d <= c["committed_date"] <= end_d
            ]
        elif "month" in date_filter:
            target_m = date_filter["month"]
            target_y = date_filter.get("year")
            for c in commits_cat:
                dt = _ensure_utc(datetime.fromisoformat(c["committed_at"]))
                if dt.month == target_m and (target_y is None or dt.year == target_y):
                    matched_date_commits.append(c)

        for item in intelligence["timeline"].get("items", []):
            if item.get("kind") != "period":
                continue
            p_start = item["start_date"]
            p_end = item["end_date"]
            if "start" in date_filter and "end" in date_filter:
                if not (p_end < date_filter["start"] or p_start > date_filter["end"]):
                    matched_periods.append(item)
            elif "month" in date_filter:
                dt_start = datetime.fromisoformat(p_start)
                if dt_start.month == date_filter["month"] and (
                    date_filter.get("year") is None or dt_start.year == date_filter["year"]
                ):
                    matched_periods.append(item)

    # 8. Health check keyword matches
    matched_health_cards: list[dict[str, Any]] = []
    health_kw_map = {
        "direct-pushes": ("direct push", "direct commit", "pushed directly", "default branch", "main", "master"),
        "unreviewed-prs": ("unreviewed", "without review", "without any review", "pr review", "reviews"),
        "stale-branches": ("stale", "abandoned", "old branch", "unmerged branch", "branches"),
        "branch-protection": ("protection", "protected", "ruleset", "rulesets", "permission", "token"),
        "vague-commits": ("vague", "commit message", "commit messages", "bad commit", "message quality"),
    }
    for card in health_cards:
        kws = health_kw_map.get(card["id"], ())
        if any(k in combined_lower for k in kws):
            matched_health_cards.append(card)

    # 9. General full-text keyword search across commits, PRs, issues, and file paths
    scored_commits: list[tuple[int, dict[str, Any]]] = []
    scored_prs: list[tuple[int, dict[str, Any]]] = []
    scored_issues: list[tuple[int, dict[str, Any]]] = []
    domain_ignore = {
        "purpose", "architecture", "stack", "tech", "framework", "frameworks",
        "built", "enabled", "configured", "exist", "exists", "existing", "verified",
        "verify", "reviewed", "happen", "happens", "start", "started",
        "compare", "versus", "many", "count", "total", "explain", "describe", "tell",
        "modified", "authored", "wrote", "edited", "created", "outsider",
        "outside", "simple", "plain", "english", "newcomer", "ready", "safe",
        "maintain", "maintained", "maintenance", "duplicate", "duplicates",
        "kya", "hai", "karta", "random", "question", "questions",
        "blast", "radius", "impact", "coupling", "coupled", "together",
        "trace", "chain", "lineage", "overlap", "difference", "differences",
        "riskiest", "unreviewed", "unlinked", "orphan", "orphans", "untested",
        "module", "modules", "subsystem", "subsystems", "directory", "directories",
        "folder", "folders", "frequently", "always", "without", "more", "than",
        "large", "huge", "heavy", "smallest", "tiny", "minor", "major",
    }
    base_tokens = [t for t in query_tokens if len(t) >= 3 and t not in domain_ignore]
    expanded_terms: list[str] = []
    for t in base_tokens:
        if t not in expanded_terms:
            expanded_terms.append(t)
        for syn in QUERY_SYNONYM_MAP.get(t, ()):
            if syn not in expanded_terms:
                expanded_terms.append(syn)
    search_tokens = base_tokens

    # Tier 1: IDF-weighted exact + stem token search across large commit, PR, and issue histories
    if search_tokens:
        def _token_forms(tok: str) -> tuple[str, ...]:
            forms = [tok]
            if len(tok) >= 6:
                for suf in ("ing", "ies", "ied", "ed", "es", "s"):
                    if tok.endswith(suf) and len(tok) - len(suf) >= 4:
                        forms.append(tok[: -len(suf)] + ("y" if suf in ("ies", "ied") else ""))
                        break
            return tuple(dict.fromkeys(forms))

        token_forms = {t: _token_forms(t) for t in search_tokens}
        commit_hays = [
            " ".join([c["message"], c["theme_label"], *c["all_files"][:30]]).lower()
            for c in commits_cat
        ]
        n_docs = max(len(commit_hays), 1)
        idf: dict[str, float] = {}
        for t in search_tokens:
            forms = token_forms[t]
            df = sum(1 for h in commit_hays if any(f in h for f in forms))
            idf[t] = math.log((n_docs + 1.0) / (df + 0.5)) + 1.0

        for c, hay in zip(commits_cat, commit_hays):
            file_str = " ".join(c["all_files"][:30]).lower()
            score = 0.0
            for t in search_tokens:
                forms = token_forms[t]
                if any(f in hay for f in forms):
                    score += idf[t] * (1.6 if any(f in file_str for f in forms) else 1.0)
            if score > 0 and c["sha"] not in seen_shas:
                scored_commits.append((int(round(score * 10)), c))
        scored_commits.sort(key=lambda pair: pair[0], reverse=True)

        for pr in prs_cat:
            title_body = f"{pr['title']} {pr.get('body') or ''} {pr['head_branch']}".lower()
            file_str = " ".join(pr.get("changed_files", [])[:25]).lower()
            score = 0.0
            for t in search_tokens:
                forms = token_forms[t]
                if any(f in title_body for f in forms):
                    score += idf.get(t, 1.5) * 1.8
                elif any(f in file_str for f in forms):
                    score += idf.get(t, 1.5) * 1.2
            if score > 0 and pr["number"] not in seen_pr_nums:
                scored_prs.append((int(round(score * 10)), pr))
        scored_prs.sort(key=lambda pair: pair[0], reverse=True)

        for iss in issues_cat:
            hay = (
                f"{iss['issue_key']} {iss['summary']} {iss.get('description') or ''} "
                f"{iss['status']} {iss.get('sprint_name') or ''} "
                f"{iss.get('epic_key') or ''} {iss.get('assignee') or ''}"
            ).lower()
            score = sum(
                idf.get(t, 1.5) * (1.8 if any(f in iss["summary"].lower() for f in token_forms[t]) else 1.0)
                for t in search_tokens
                if any(f in hay for f in token_forms[t])
            )
            if score > 0 and iss["issue_key"] not in seen_issue_keys:
                scored_issues.append((int(round(score * 10)), iss))
        scored_issues.sort(key=lambda pair: pair[0], reverse=True)

    # Tier 2: casual/non-technical synonym fallback only when exact tokens match nothing
    synonym_only = [t for t in expanded_terms if t not in search_tokens]
    if synonym_only and not (scored_commits or scored_prs or scored_issues):
        for c in commits_cat:
            hay = " ".join([c["message"], c["theme_label"], *c["all_files"][:25]]).lower()
            hits = sum(1 for t in synonym_only if t in hay)
            if hits > 0 and c["sha"] not in seen_shas:
                scored_commits.append((hits, c))
        scored_commits.sort(key=lambda pair: pair[0], reverse=True)

        for pr in prs_cat:
            hay = f"{pr['title']} {pr.get('body') or ''} {pr['head_branch']} {' '.join(pr.get('changed_files', [])[:15])}".lower()
            hits = sum(1 for t in synonym_only if t in hay)
            if hits > 0 and pr["number"] not in seen_pr_nums:
                scored_prs.append((hits, pr))
        scored_prs.sort(key=lambda pair: pair[0], reverse=True)

        for iss in issues_cat:
            hay = (
                f"{iss['issue_key']} {iss['summary']} {iss.get('description') or ''} "
                f"{iss['status']} {iss.get('sprint_name') or ''} "
                f"{iss.get('epic_key') or ''} {iss.get('assignee') or ''}"
            ).lower()
            hits = sum(1 for t in synonym_only if t in hay)
            if hits > 0 and iss["issue_key"] not in seen_issue_keys:
                scored_issues.append((hits, iss))
        scored_issues.sort(key=lambda pair: pair[0], reverse=True)

    # 10. Explorer Graph neighbors for all matched specific nodes
    graph_neighborhoods: list[dict[str, Any]] = []
    candidate_node_ids: list[str] = []
    for p in matched_people[:2]:
        candidate_node_ids.append(f"person:{p['id']}")
    for th in matched_themes[:2]:
        candidate_node_ids.append(f"theme:{th['theme_id']}")
    for pr in matched_prs[:2]:
        candidate_node_ids.append(f"pr:{pr['number']}")
    for iss in matched_issues[:2]:
        candidate_node_ids.append(f"issue:{iss['issue_key']}")
    for c in matched_commits[:2]:
        candidate_node_ids.append(f"commit:{c['sha']}")
    for fl in matched_files[:2]:
        candidate_node_ids.append(f"file:{fl['path']}")

    seen_nids: set[str] = set()
    for nid in candidate_node_ids:
        if nid in seen_nids:
            continue
        seen_nids.add(nid)
        nbrs = neighbors_map.get(nid, [])
        if nbrs:
            graph_neighborhoods.append({"node_id": nid, "neighbors": nbrs[:16], "total_neighbors": len(nbrs)})

    # 11. Detect question style + flexible natural-language intents
    has_specific_entity = bool(
        matched_commits
        or matched_prs
        or matched_issues
        or matched_people
        or matched_themes
        or matched_files
        or matched_dirs
    )

    unmatched_explicit_file = bool(
        not matched_files
        and any(_explicit_file_path_re.match(ft) and len(ft) >= 4 for ft in file_like_tokens)
    )
    asks_runtime_secret = bool(
        re.search(
            r"\b(password|passwd|secret(?:s| key)?|api[- ]?key|private[- ]?key|credentials?|database password|aws .*key|\.env)\b",
            q_lower,
        )
    )

    asks_outsider_brief = bool(
        not unmatched_explicit_file
        and not asks_runtime_secret
        and re.search(
            r"\b("
            r"what does (?:this|the|your|our|" + re.escape((intelligence["project"]["name"] or "project").lower()) + r"|project|repo|repository|app|system|service) do|"
            r"what is (?:this|the|" + re.escape((intelligence["project"]["name"] or "project").lower()) + r"|project|repo) about|"
            r"what'?s (?:this|the|" + re.escape((intelligence["project"]["name"] or "project").lower()) + r"|project|repo) about|"
            r"what (?:this|the) (?:project|repo|app) (?:is )?about|"
            r"what it is about|what are (?:they|we) building|"
            r"tell me about (?:this|the) (?:project|repo|app)|explain (?:this|the) (?:project|repo|app)|"
            r"introduce|someone from outside|somebody from outside|outsider|non[- ]?technical|plain english|simple words|"
            r"simple language|newcomer|new to|brief me|what problem|who uses|"
            r"purpose|tech stack|stack|architecture|built with|framework|frameworks|"
            r"how does (?:this|the|it)\b.*work|what libraries|kya hai|kya karta|about this (?:project|repo|app)"
            r")\b",
            q_lower,
        )
    )

    question_style = "detail"
    if asks_outsider_brief and not (has_specific_entity and not re.search(r"\b(project|repo|app|stack|architecture|outsider|outside)\b", q_lower)):
        question_style = "architecture"
    elif re.match(r"^(is|are|does|did|was|were|has|have|can|do|will|should)\b", q_lower):
        question_style = "yes_no"
    elif re.match(r"^how\s+many\b", q_lower) or re.search(r"\b(how many|count of|total number)\b", q_lower):
        question_style = "how_many"
    elif re.match(r"^who\b", q_lower) or re.search(r"\bwho\b", q_lower):
        question_style = "who"
    elif re.search(r"\bwhen\b", q_lower):
        question_style = "when"
    elif re.match(r"^(why|how)\b", q_lower):
        question_style = "why_how"

    intents: list[str] = []
    if question_style == "architecture":
        intents.append("architecture")
    if matched_commits:
        intents.append("commit_lookup")
    if matched_prs:
        intents.append("pr_lookup")
    if matched_issues:
        intents.append("issue_lookup")
    if matched_people:
        intents.append("person_lookup")
    if matched_themes and not (
        (asks_runtime_secret or (unmatched_explicit_file and not has_specific_entity))
        and not (matched_commits or matched_prs or matched_issues)
    ):
        intents.append("theme_lookup")
    elif (asks_runtime_secret or (unmatched_explicit_file and not (matched_commits or matched_prs or matched_issues))):
        matched_themes = []
    if matched_files or matched_dirs or re.search(
        r"\b(hotspots?|most changed files?|frequently changed|most modified|which files?|what files?)\b",
        q_lower,
    ):
        intents.append("file_lookup")
    if (date_filter or re.search(
        r"\b(inactive gaps?|quiet gaps?|quiet periods?|gaps?|timeline|chronolog\w*)\b",
        q_lower,
    )) and not (matched_commits and not date_filter and "timeline" not in q_lower and "gap" not in q_lower):
        intents.append("timeline")

    # Health check triggers (specific vs overall casual)
    asks_health = bool(
        re.search(
            r"\b("
            r"health|healthy|hygiene|good shape|bad shape|red flags?|code quality|"
            r"direct push(?:es)?|branch protection|ruleset(?:s)?|stale|vague|unreviewed|without review|permission(?:s)?|unknown check(?:s)?"
            r")\b",
            q_lower,
        )
    )
    if asks_health:
        intents.append("health")

    # Recommendations / Next Steps (covers "What should we work on next and why?", "what next?", etc.)
    asks_recommendations = bool(
        re.search(
            r"\b("
            r"next steps?|work on next|working on next|do next|tackle next|focus on|what next|"
            r"what should we (?:do|work|fix|focus|build|tackle)|where should we start|what to fix|"
            r"recommend\w*|suggest\w*|action items?|priorities|prioritiz\w*|"
            r"(?:top|highest|first|main|our)\s+priority|improve(?:ments?)?|"
            r"bus factor|single contributor|what needs attention|roadmap|what'?s pending|pending work"
            r")\b",
            q_lower,
        )
    )
    asks_security_or_bugs = bool(re.search(r"\b(security|vulnerab\w*|cve|jwt|auth|cors|bugs?|broken|failing|fail|safe)\b", q_lower))
    if asks_recommendations or (
        "security" in q_lower
        and not scored_issues
        and not scored_prs
        and not matched_issues
        and not matched_prs
        and not asks_health
    ):
        intents.append("next_steps")

    # Workspace / Product / Duplicate / Already-Exists workflow questions
    asks_workspace_meta = bool(
        re.search(
            r"\b("
            r"already exist(?:s)?|duplicate project|duplicate repo|same repo|already added|already connected|"
            r"what if.*project|add (?:a|an|another|existing) project|re-?sync|"
            r"delete (?:a|the)? project|remove (?:a|the)? project|"
            r"how does (?:copilot|agentgraph) work|what data do you|what can you (?:do|answer)"
            r")\b",
            q_lower,
        )
    )
    if asks_workspace_meta:
        intents.append("workspace_meta")

    # Non-technical vitality, progress & production/demo readiness
    asks_vitality_readiness = bool(
        re.search(
            r"\b("
            r"how(?:'?s| is) (?:it|the project|this) going|progress(?:ing)?|still active|is (?:it|this) active|"
            r"maintained|abandoned|dead repo|lately|last update|what happened lately|"
            r"production ready|demo ready|ready for (?:demo|prod|production|launch|release)|ready to ship|"
            r"any risks?|is (?:it|this) safe|onboarding|easy to understand|how big|complex(?:ity)?"
            r")\b",
            q_lower,
        )
    )
    if (
        asks_vitality_readiness
        and not asks_health
        and "architecture" not in intents
        and not re.search(r"\b(jira|sprints?|trace\w*)\b", q_lower)
    ):
        intents.append("vitality_readiness")

    if re.search(
        r"\b(duplicate(?:s)?|identit(?:y|ies)|alias(?:es)?|uncertain match(?:es)?|confirm merge)\b",
        q_lower,
    ) and not asks_workspace_meta:
        intents.append("identities")
    if re.search(
        r"\b(graph|nodes?|relationships?|topology|neo4j|connected to|connections?)\b",
        q_lower,
    ):
        intents.append("graph")

    is_unmatched_boundary = bool(
        asks_runtime_secret
        or (unmatched_explicit_file and not has_specific_entity)
    )

    asks_broad_people = bool(
        not is_unmatched_boundary
        and (
            re.search(
                r"\b(contributors?|developers?|team|expertise|who knows|collaborat\w*|active contributors?|active developers?|workload|assignees?|who is active|who worked on what)\b",
                q_lower,
            )
            or (question_style == "who" and not has_specific_entity and not scored_commits and not scored_prs and not scored_issues and not asks_health)
        )
    )
    if asks_broad_people and not matched_people:
        intents.append("people_overview")

    if not is_unmatched_boundary and not matched_prs and (
        re.search(r"\b(pull requests?|prs?|merged prs?|open prs?|pr reviews?)\b", q_lower)
        or (re.search(r"\breviews?\b", q_lower) and not asks_health and not matched_prs)
    ):
        intents.append("prs_overview")

    if not is_unmatched_boundary and not matched_issues and (
        re.search(r"\b(issues?|jira|bugs?|tickets?|blockers?|sprints?|backlog|story points?)\b", q_lower)
        and not (asks_security_or_bugs and (scored_issues or scored_prs) and "issues" not in q_lower and "bugs" not in q_lower and "blockers" not in q_lower)
    ):
        intents.append("issues_overview")

    asks_push_commit = bool(
        not asks_runtime_secret
        and not asks_health
        and not re.search(
            r"\b(direct\s+push(?:es)?|pushed\s+directly|push\s+protection|without\s+pr)\b",
            q_lower,
        )
        and re.search(
            r"\b("
            r"push\s+(?:a|an|this|the|new)?\s*commits?|"
            r"commit\s+(?:and|&)\s+push|"
            r"push\s+(?:a\s+)?(?:file|doc|docs|readme|changelog|status|notes?|change|changes)|"
            r"(?:create|add|write|update|edit|generate)\s+.*?\bpush\b|"
            r"draft\s+(?:a\s+)?commit|make\s+(?:a\s+)?commit|"
            r"push\s+commits?"
            r")\b",
            q_lower,
        )
    )
    if asks_push_commit:
        intents.append("push_commit")

    asks_track_changes = bool(
        not asks_runtime_secret
        and not (unmatched_explicit_file and not has_specific_entity)
        and re.search(
            r"\b("
            r"track\s+(?:recent\s+|latest\s+|live\s+|the\s+)?changes?|"
            r"live\s+(?:github\s+)?(?:changes?|diff|status|commits?)|"
            r"(?:what'?s|what\s+has)\s+changed\s+(?:live|since\s+last\s+sync|on\s+github)|"
            r"check\s+(?:for\s+)?(?:new|latest|live)\s+(?:commits?|changes?)|"
            r"compare\s+with\s+(?:live\s+)?github|"
            r"(?:show|get|view)\s+(?:the\s+)?(?:code\s+)?diff\b|"
            r"(?:latest|last|recent)\s+commit\s+diff|"
            r"patch\s+(?:of|for)\s+commit"
            r")\b",
            q_lower,
        )
    )
    if asks_track_changes:
        intents.append("track_changes")

    asks_humor_roast = bool(
        not is_unmatched_boundary
        and re.search(
            r"\b("
            r"tell\s+(?:me\s+)?(?:a\s+)?joke|jokes?|roast(?:\s+(?:my|this|the)\s+(?:repo|code|project|team))?|"
            r"am\s+i\s+cooked|are\s+we\s+cooked|be\s+funny|make\s+me\s+laugh|humor|humour|meme|roast\s+it"
            r")\b",
            q_lower,
        )
    )
    if asks_humor_roast:
        intents.append("humor_roast")

    asks_casual_chat = bool(
        not is_unmatched_boundary
        and not has_specific_entity
        and not asks_health
        and not asks_push_commit
        and not asks_track_changes
        and not asks_humor_roast
        and (
            re.search(
                r"^(?:hi+|hey+|hello+|yo+|sup|hola|namaste|gm|good\s+(?:morning|afternoon|evening)|"
                r"what'?s\s+up|kaisa\s+hai|kaise\s+ho|kya\s+haal(?:\s+hai)?|chill)\b",
                q_lower,
            )
            or (
                re.search(
                    r"\b(how\s+are\s+you(?:\s+doing)?|who\s+are\s+you|you\s+cool|thanks?|thank\s+you|thx|"
                    r"you'?re\s+(?:awesome|cool|great|funny|helpful)|talk\s+(?:like\s+a\s+)?human|be\s+(?:my\s+)?friend)\b",
                    q_lower,
                )
                and "architecture" not in intents
                and "next_steps" not in intents
                and "workspace_meta" not in intents
            )
        )
    )
    if asks_casual_chat and not intents:
        intents.append("casual_chat")

    if (
        not is_unmatched_boundary
        and not asks_push_commit
        and not asks_track_changes
        and not matched_commits
        and "timeline" not in intents
        and "file_lookup" not in intents
        and not matched_people
        and not (scored_commits and question_style in ("yes_no", "why_how", "who"))
        and re.search(r"\b(commits?|git history|commit activity|recent commits?|how many commits)\b", q_lower)
        and "vague commit" not in q_lower
    ):
        intents.append("commits_overview")

    if not is_unmatched_boundary and re.search(
        r"\b(sync(?:ed)?|missing|connected repo|setup|data available|limitations?|when was .* synced)\b",
        q_lower,
    ) and not asks_workspace_meta and not asks_track_changes:
        intents.append("setup_status")

    if re.search(
        r"\b(overview|summary|summarize)\b",
        q_lower,
    ) and question_style != "architecture" and not asks_push_commit:
        intents.append("project_overview")

    if (scored_commits or scored_prs or scored_issues) and not asks_runtime_secret and not (
        unmatched_explicit_file and not has_specific_entity
    ) and not asks_push_commit and not asks_track_changes and not asks_humor_roast and not asks_casual_chat and (
        not intents
        or asks_security_or_bugs
        or question_style in ("yes_no", "why_how", "who")
        or (len(search_tokens) >= 1 and "architecture" not in intents and "health" not in intents and "next_steps" not in intents and "workspace_meta" not in intents)
    ):
        if "topic_search" not in intents:
            intents.append("topic_search")

    # 12. Heavy Multi-Hop & Analytical Query Solver (arbitrary repos, compound constraints, graphs)
    analytical_result = (
        None
        if asks_runtime_secret
        else _solve_compound_analytical_query(
            intelligence=intelligence,
            q_lower=q_lower,
            matched_people=matched_people,
            matched_files=matched_files,
            matched_dirs=matched_dirs,
            matched_prs=matched_prs,
            matched_issues=matched_issues,
            matched_commits=matched_commits,
            date_filter=date_filter,
            search_tokens=search_tokens,
        )
    )
    if analytical_result:
        kind = analytical_result["kind"]
        if kind not in intents:
            intents.insert(0, kind)

    if not intents:
        intents.append("project_overview")

    stack_profile = infer_project_purpose_and_stack(intelligence)
    unmatched_file_tokens = [
        ft for ft in file_like_tokens if ("." in ft or "/" in ft) and len(ft) >= 4
    ]

    return {
        "intents": intents,
        "question_style": question_style,
        "asks_broad_overview": "project_overview" in intents,
        "asks_runtime_secret": asks_runtime_secret,
        "unmatched_explicit_file": bool(
            unmatched_explicit_file and not has_specific_entity and not asks_push_commit
        ),
        "unmatched_file_tokens": unmatched_file_tokens[:5],
        "query_tokens": search_tokens,
        "date_filter": date_filter,
        "matched_commits": matched_commits[:8],
        "matched_prs": matched_prs[:8],
        "matched_issues": matched_issues[:8],
        "matched_people": matched_people[:5],
        "matched_themes": matched_themes[:5],
        "matched_files": matched_files[:8],
        "matched_dirs": matched_dirs[:5],
        "matched_date_commits": matched_date_commits[:20],
        "matched_periods": matched_periods[:8],
        "matched_health_cards": matched_health_cards,
        "topic_commits": [c for _, c in scored_commits[:10]],
        "topic_prs": [pr for _, pr in scored_prs[:6]],
        "topic_issues": [iss for _, iss in scored_issues[:6]],
        "graph_neighborhoods": graph_neighborhoods,
        "analytical_result": analytical_result,
        "stack_profile": stack_profile,
        "used_followup_context": bool(followup_hint and (combined_tokens != query_tokens or matched_commits or matched_prs or matched_issues or matched_people)),
    }


def _solve_compound_analytical_query(
    *,
    intelligence: dict[str, Any],
    q_lower: str,
    matched_people: list[dict[str, Any]],
    matched_files: list[dict[str, Any]],
    matched_dirs: list[dict[str, Any]],
    matched_prs: list[dict[str, Any]],
    matched_issues: list[dict[str, Any]],
    matched_commits: list[dict[str, Any]],
    date_filter: dict[str, Any] | None,
    search_tokens: list[str],
) -> dict[str, Any] | None:
    """Solve heavy multi-hop, compound-filter, blast-radius, risk, and comparison queries."""
    commits_cat = intelligence["commits_catalog"]
    prs_cat = intelligence["prs_catalog"]
    files_cat = intelligence["files_catalog"]
    coupling = intelligence.get("coupling", {})
    cochange_by_file = coupling.get("cochange_by_file", {})
    top_pairs = coupling.get("top_pairs", [])
    subsystem_risks = coupling.get("subsystem_risks", [])

    # A. Coupling & Blast Radius Analysis ("What breaks if X changes?", "co-change", "coupled files")
    if re.search(
        r"\b(blast radius|impact(?: of changing)?|what breaks if|if .* changes|co-?change|change together|coupled|coupling|dependencies between)\b",
        q_lower,
    ):
        target_files = [f["path"] for f in matched_files[:3]]
        if not target_files and matched_dirs:
            d_pref = matched_dirs[0]["directory"].lower()
            target_files = [f["path"] for f in files_cat if f["path"].lower().startswith(f"{d_pref}/")][:3]

        impact_nodes: list[dict[str, Any]] = []
        for fp in target_files:
            file_entry = next((f for f in files_cat if f["path"] == fp), None)
            peers = cochange_by_file.get(fp, [])[:6]
            touching_prs = [pr["number"] for pr in prs_cat if fp in pr.get("changed_files", [])][:5]
            touching_commits = [c["short_sha"] for c in commits_cat if fp in c.get("clean_files", [])][:6]
            impact_nodes.append(
                {
                    "file": fp,
                    "modifications": file_entry["modifications"] if file_entry else 0,
                    "contributors": file_entry.get("contributors", []) if file_entry else [],
                    "coupled_files": peers,
                    "touching_prs": touching_prs,
                    "touching_commits": touching_commits,
                }
            )
        return {
            "kind": "coupling_blast_radius",
            "target_files": target_files,
            "impact_nodes": impact_nodes,
            "top_pairs": top_pairs[:8],
        }

    # E flags checked early so commit/PR compound filters aren't hijacked by "without tests"
    asks_prs_target = bool(re.search(r"\b(prs?|pull requests?)\b", q_lower))
    asks_commits_target = bool(re.search(r"\bcommits?\b", q_lower))

    # B. Subsystem / Directory Ownership & Risk Matrix ("riskiest directories", "modules without tests", "bus factor by directory")
    if re.search(
        r"\b(riskiest|module risks?|directory risks?|directories|subsystems?|single owner|ownership matrix|handover|bus factor by)\b",
        q_lower,
    ) or (
        re.search(r"\b(without tests?|untested)\b", q_lower)
        and not asks_commits_target
        and not asks_prs_target
    ):
        return {
            "kind": "subsystem_risk",
            "subsystems": subsystem_risks[:10],
            "tests_present_in_repo": coupling.get("tests_present_in_repo", False),
        }

    # C. Contributor Side-by-Side Comparison ("compare Alice and Bob" or 2+ directly named contributors)
    direct_matched_people = [p for p in matched_people if p.get("_match_score", 0) >= 5]
    explicit_compare = bool(re.search(r"\b(compare|versus|vs\.?|overlap|difference between)\b", q_lower))
    if (len(direct_matched_people) >= 2) or (explicit_compare and len(matched_people) >= 1):
        compare_people = (direct_matched_people if len(direct_matched_people) >= 2 else matched_people)[:3]
        if len(compare_people) == 1:
            all_p = intelligence["people"]["active_people"] + intelligence["people"]["earlier_people"]
            other = next((p for p in all_p if p["id"] != compare_people[0]["id"]), None)
            if other:
                compare_people.append(other)
        if len(compare_people) >= 2:
            files_by_pid: dict[str, set[str]] = {}
            for p in compare_people:
                files_by_pid[p["id"]] = {
                    fp
                    for c in commits_cat
                    if c["author_id"] == p["id"]
                    for fp in c.get("clean_files", [])
                }
            p0, p1 = compare_people[0], compare_people[1]
            shared_files = sorted(files_by_pid[p0["id"]] & files_by_pid[p1["id"]])[:10]
            rows = [
                {
                    "id": p["id"],
                    "name": p["name"],
                    "active_30d": p["active_last_30d"],
                    "last_active_at": p["last_active_at"],
                    "commits": intelligence["commit_count_by_person"].get(p["id"], 0),
                    "prs": len(p.get("prs", [])),
                    "files_count": len(files_by_pid[p["id"]]),
                    "themes": [t["label"] for t in p.get("themes", [])],
                    "recent_work_summary": p["recent_work_summary"],
                    "url": p.get("github_url"),
                }
                for p in compare_people
            ]
            return {
                "kind": "contributor_comparison",
                "people": rows,
                "shared_files": shared_files,
            }

    # D. End-to-End Traceability Graph Chain ("trace issue #X", "trace PR #Y", "end to end lineage")
    if re.search(r"\b(trace|chain|lineage|end[- ]to[- ]end|full path|how did .* get merged)\b", q_lower) and (
        matched_issues or matched_prs or matched_commits or matched_files
    ):
        chains: list[dict[str, Any]] = []
        for iss in matched_issues[:2]:
            linked_c_shas = {lc["sha"] for lc in iss.get("linked_commits", [])}
            linked_commits = [c for c in commits_cat if c["short_sha"] in linked_c_shas]
            linked_pr_nums = {lp["number"] for lp in iss.get("linked_prs", [])}
            linked_prs = [pr for pr in prs_cat if pr["number"] in linked_pr_nums]
            touched_files = sorted(
                {f for c in linked_commits for f in c.get("clean_files", [])}
                | {f for pr in linked_prs for f in pr.get("changed_files", [])}
            )[:12]
            chains.append(
                {
                    "root_type": "issue",
                    "root_label": f"{iss['issue_key']}: {iss['summary']}",
                    "root_status": f"{iss['status']} ({iss['source']})" if iss.get("source") == "jira" else ("CLOSED" if iss["is_closed"] else "OPEN"),
                    "source": iss.get("source"),
                    "sprint_name": iss.get("sprint_name"),
                    "epic_key": iss.get("epic_key"),
                    "assignee": iss.get("assignee"),
                    "prs": [f"PR #{pr['number']} ({pr['state']})" for pr in linked_prs],
                    "commits": [f"{c['short_sha']}: {c['first_line']}" for c in linked_commits[:6]],
                    "files": touched_files,
                    "developers": sorted({c["author_name"] for c in linked_commits} | {pr["author_name"] for pr in linked_prs}),
                }
            )
        if not chains and matched_prs:
            pr = matched_prs[0]
            pr_shas = set(pr.get("commit_shas", []))
            pr_commits = [c for c in commits_cat if c["short_sha"] in pr_shas]
            chains.append(
                {
                    "root_type": "pull_request",
                    "root_label": f"PR #{pr['number']}: {pr['title']}",
                    "root_status": pr["state"].upper(),
                    "issues": pr.get("linked_issue_keys", []),
                    "commits": [f"{c['short_sha']}: {c['first_line']}" for c in pr_commits[:8]],
                    "files": pr.get("changed_files", [])[:12],
                    "developers": sorted({pr["author_name"], *[c["author_name"] for c in pr_commits]}),
                }
            )
        if not chains and matched_commits:
            c = matched_commits[0]
            chains.append(
                {
                    "root_type": "commit",
                    "root_label": f"{c['short_sha']}: {c['first_line']}",
                    "root_status": c["theme_label"],
                    "issues": c.get("linked_issue_keys", []),
                    "prs": [f"PR #{n}" for n in c.get("linked_pr_numbers", [])],
                    "files": c.get("clean_files", [])[:12],
                    "developers": [c["author_name"]],
                }
            )
        if chains:
            return {"kind": "traceability_chain", "chains": chains}

    # E0. Unified GitHub <-> Jira Traceability & Sprint Breakdown
    jira_issues_cat = [i for i in intelligence["issues_catalog"] if i.get("source") == "jira"]
    if re.search(r"\b(jira|sprints?)\b", q_lower) and re.search(
        r"\b(trace|link(?:ed)?|unlinked|without|connect(?:ion|ed)?|github|prs?|commits?|coverage|status|progress|graph|overview|summary)\b",
        q_lower,
    ) and not (matched_issues and re.search(r"\b(trace|chain|lineage)\b", q_lower)):
        linked_jira = [
            i for i in jira_issues_cat if i.get("linked_commits") or i.get("linked_prs")
        ]
        unlinked_jira = [
            i for i in jira_issues_cat if not i.get("linked_commits") and not i.get("linked_prs")
        ]
        synced_jira_keys = {
            (i.get("issue_key") or "").upper()
            for i in jira_issues_cat
            if i.get("issue_key")
        }
        prs_with_jira = [
            pr for pr in prs_cat
            if any(k.upper() in synced_jira_keys for k in pr.get("linked_issue_keys", []))
        ]
        prs_without_jira = [
            pr for pr in prs_cat
            if not any(k.upper() in synced_jira_keys for k in pr.get("linked_issue_keys", []))
        ]
        sprints_map: dict[str, dict[str, Any]] = {}
        for ji in jira_issues_cat:
            sp = ji.get("sprint_name") or "Backlog / No Sprint"
            entry = sprints_map.setdefault(
                sp, {"sprint": sp, "total": 0, "done": 0, "linked_to_code": 0}
            )
            entry["total"] += 1
            if ji.get("is_closed"):
                entry["done"] += 1
            if ji.get("linked_commits") or ji.get("linked_prs"):
                entry["linked_to_code"] += 1
        return {
            "kind": "jira_github_traceability",
            "jira_project_key": intelligence["project"].get("jira_project_key"),
            "jira_total": len(jira_issues_cat),
            "jira_linked": len(linked_jira),
            "jira_unlinked": len(unlinked_jira),
            "prs_total": len(prs_cat),
            "prs_with_jira": len(prs_with_jira),
            "prs_without_jira": prs_without_jira[:8],
            "linked_items": linked_jira[:8],
            "unlinked_items": unlinked_jira[:8],
            "sprints": list(sprints_map.values())[:6],
        }

    # E. Compound Multi-Constraint Filters ("unreviewed PRs touching backend", "large commits without issue", etc.)
    want_unreviewed = bool(re.search(r"\b(unreviewed|without review|0 reviews?|no reviews?)\b", q_lower))
    want_direct_push = bool(re.search(r"\b(direct push(?:es)?|without pr|no pr)\b", q_lower))
    want_no_issue = bool(
        re.search(
            r"\b(without (?:(?:an?|any|linked|jira|github)\s+)*issues?|no (?:linked\s+)?issues?|unlinked|orphan)\b",
            q_lower,
        )
    )
    want_no_tests = bool(re.search(r"\b(without tests?|no tests?|untested)\b", q_lower))
    min_files_m = re.search(r"\b(more than|over|at least|>=?)\s*(\d+)\s+files?\b", q_lower)
    if min_files_m:
        op_phrase, num_str = min_files_m.group(1), min_files_m.group(2)
        min_files = int(num_str) + (1 if op_phrase in ("more than", "over") else 0)
    else:
        min_files = 5 if re.search(r"\b(large|huge|big|multi[- ]file)\b", q_lower) else 0

    predicates_active = sum([want_unreviewed, want_direct_push, want_no_issue, want_no_tests, min_files > 0])
    # Compound filter fires when >=2 predicates combine OR 1 predicate combines with person/file/dir/date/keyword
    has_scope_filter = bool(matched_people or matched_files or matched_dirs or date_filter or (len(search_tokens) >= 1 and (asks_prs_target or asks_commits_target)))
    if (predicates_active >= 2) or (predicates_active == 1 and has_scope_filter and (asks_prs_target or asks_commits_target)):
        consumed_tokens: set[str] = {
            "unreviewed", "review", "reviews", "direct", "push", "pushes",
            "issue", "issues", "unlinked", "linked", "orphan", "exist", "exists",
            "without", "missing", "having", "touched", "modified", "changed",
            "test", "tests", "untested",
            "large", "huge", "big", "multi", "file", "files", "pr", "prs",
            "commit", "commits", "pull", "request", "requests",
        }
        for p in matched_people:
            for nm in [p["name"], p.get("github_login") or "", *p.get("aliases", [])]:
                for tok in re.split(r"[^a-z0-9]+", nm.lower()):
                    if len(tok) >= 2:
                        consumed_tokens.add(tok)
        for d in matched_dirs:
            consumed_tokens.add(d["directory"].lower())
        for fl in matched_files:
            consumed_tokens.add(fl["basename"].lower())
        extra_kw = [t for t in search_tokens if t not in consumed_tokens]

        applied_filters: list[str] = []
        if asks_prs_target and not want_direct_push:
            filtered_prs = list(prs_cat)
            if want_unreviewed:
                filtered_prs = [p for p in filtered_prs if p["review_count"] == 0]
                applied_filters.append("0 reviews")
            if want_no_issue:
                filtered_prs = [p for p in filtered_prs if not p.get("linked_issue_keys")]
                applied_filters.append("no linked issue")
            if min_files > 0:
                filtered_prs = [p for p in filtered_prs if len(p.get("changed_files", [])) >= min_files]
                applied_filters.append(f">= {min_files} files")
            if matched_people:
                pids = {p["name"].lower() for p in matched_people}
                filtered_prs = [p for p in filtered_prs if p["author_name"].lower() in pids]
                applied_filters.append(f"author: {', '.join(p['name'] for p in matched_people)}")
            if matched_dirs:
                dprefs = [f"{d['directory'].lower()}/" for d in matched_dirs]
                filtered_prs = [p for p in filtered_prs if any(f.lower().startswith(dp) for f in p.get("changed_files", []) for dp in dprefs)]
                applied_filters.append(f"dir: {', '.join(d['directory'] for d in matched_dirs)}")
            if extra_kw:
                tok_prs = [
                    p
                    for p in filtered_prs
                    if any(
                        t in f"{p['title']} {p.get('body') or ''} {' '.join(p.get('changed_files', []))}".lower()
                        for t in extra_kw
                    )
                ]
                if tok_prs or want_unreviewed or want_no_issue:
                    filtered_prs = tok_prs
                    applied_filters.append("keywords: " + ", ".join(extra_kw[:4]))
            return {
                "kind": "compound_filter",
                "target": "pull_requests",
                "filters": applied_filters,
                "prs": filtered_prs[:15],
                "total_matches": len(filtered_prs),
            }

        filtered_commits = list(commits_cat)
        if want_direct_push:
            filtered_commits = [c for c in filtered_commits if c.get("on_default_branch") and not c.get("linked_pr_numbers")]
            applied_filters.append("pushed directly without PR")
        if want_no_issue:
            filtered_commits = [c for c in filtered_commits if not c.get("linked_issue_keys")]
            applied_filters.append("no linked issue")
        if want_no_tests:
            filtered_commits = [
                c
                for c in filtered_commits
                if c.get("clean_files") and not any("test" in f.lower() or "spec" in f.lower() for f in c["clean_files"])
            ]
            applied_filters.append("no test files in commit")
        if min_files > 0:
            filtered_commits = [c for c in filtered_commits if len(c.get("clean_files", [])) >= min_files]
            applied_filters.append(f">= {min_files} files modified")
        if matched_people:
            pids = {p["id"] for p in matched_people}
            filtered_commits = [c for c in filtered_commits if c["author_id"] in pids]
            applied_filters.append(f"author: {', '.join(p['name'] for p in matched_people)}")
        if matched_dirs:
            dprefs = [f"{d['directory'].lower()}/" for d in matched_dirs]
            filtered_commits = [
                c
                for c in filtered_commits
                if any(f.lower().startswith(dp) for f in c.get("clean_files", []) for dp in dprefs)
            ]
            applied_filters.append(f"directory: {', '.join(d['directory'] for d in matched_dirs)}")
        if date_filter and "start" in date_filter:
            filtered_commits = [
                c for c in filtered_commits if date_filter["start"] <= c["committed_date"] <= date_filter["end"]
            ]
            applied_filters.append(date_filter["label"])
        if extra_kw:
            filtered_commits = [
                c
                for c in filtered_commits
                if any(t in f"{c['message']} {' '.join(c.get('clean_files', []))}".lower() for t in extra_kw)
            ]
            applied_filters.append("keywords: " + ", ".join(extra_kw[:4]))

        return {
            "kind": "compound_filter",
            "target": "commits",
            "filters": applied_filters,
            "commits": filtered_commits[:15],
            "total_matches": len(filtered_commits),
        }

    return None


def infer_project_purpose_and_stack(intelligence: dict[str, Any]) -> dict[str, Any]:
    """Derive strictly evidence-backed purpose in plain English, universal tech stack, and features."""
    proj = intelligence["project"]
    files = [f["path"] for f in intelligence.get("files_catalog", [])]
    noise_files = [f["path"] for f in intelligence.get("noise_files_catalog", [])]
    all_paths = files + noise_files
    lower_paths = [p.lower() for p in all_paths]
    commits = intelligence.get("commits_catalog", [])
    prs = intelligence.get("prs_catalog", [])
    issues = intelligence.get("issues_catalog", [])
    themes = [t for t in intelligence["timeline"].get("themes_summary", []) if t["id"] != "other"]
    theme_labels = [t["label"] for t in themes[:6]]

    raw_desc = str(proj.get("description") or "").strip()
    github_desc: str | None = None
    synced_languages: list[str] = []
    synced_topics: list[str] = []
    readme_excerpt: str | None = None
    if raw_desc:
        for seg in raw_desc.split(" | "):
            s = seg.strip()
            if s.startswith("Languages:"):
                synced_languages = [x.strip() for x in s.replace("Languages:", "", 1).split(",") if x.strip()]
            elif s.startswith("Topics:"):
                synced_topics = [x.strip() for x in s.replace("Topics:", "", 1).split(",") if x.strip()]
            elif s.startswith("README:"):
                raw_rm = s.replace("README:", "", 1).strip()
                raw_rm = re.sub(r"<!--.*?(?:-->|$)", " ", raw_rm, flags=re.DOTALL)
                raw_rm = re.sub(r"<[^>]+>", " ", raw_rm)
                raw_rm = re.sub(r"<[^>\n]*$", " ", raw_rm)
                raw_rm = re.sub(r"!\[[^\]]*\]\([^)]+\)", " ", raw_rm)
                raw_rm = " ".join(raw_rm.split()).strip()
                readme_excerpt = raw_rm[:700] if raw_rm else None
            elif s and not github_desc:
                github_desc = s

    corpus = " ".join(
        [
            raw_desc,
            *theme_labels,
            *[c.get("message", "") for c in commits[:60]],
            *[f"{p.get('title', '')} {p.get('body') or ''}" for p in prs[:20]],
            *[f"{i.get('summary', '')} {i.get('description') or ''}" for i in issues[:20]],
            *lower_paths[:80],
        ]
    ).lower()

    ts_count = sum(1 for p in lower_paths if p.endswith(".tsx") or p.endswith(".ts"))
    js_count = sum(1 for p in lower_paths if p.endswith(".js") or p.endswith(".jsx") or p.endswith(".mjs"))
    html_count = sum(1 for p in lower_paths if p.endswith(".html"))
    py_count = sum(1 for p in lower_paths if p.endswith(".py"))
    go_count = sum(1 for p in lower_paths if p.endswith(".go") or p.endswith("go.mod"))
    rs_count = sum(1 for p in lower_paths if p.endswith(".rs") or p.endswith("cargo.toml"))
    java_count = sum(1 for p in lower_paths if p.endswith((".java", ".kt", "pom.xml", "build.gradle")))
    cs_count = sum(1 for p in lower_paths if p.endswith((".cs", ".csproj", ".sln")))
    rb_count = sum(1 for p in lower_paths if p.endswith(".rb") or p.endswith("gemfile"))

    stack_signals: list[str] = []
    if any(p.endswith("server.js") for p in lower_paths) and (js_count >= 1 or html_count >= 2):
        stack_signals.append("Node.js server (`server.js`) with HTML/JavaScript web pages")
    elif html_count >= 2 and ts_count == 0:
        stack_signals.append("Web frontend (HTML/JavaScript)")
    elif ts_count >= 2 or (ts_count >= 1 and js_count == 0 and html_count == 0):
        if "next.js" in corpus or "nextjs" in corpus or any("app/" in p and p.endswith(".tsx") for p in lower_paths):
            stack_signals.append("Next.js & TypeScript web interface")
        elif "react" in corpus or any(p.endswith(".tsx") for p in lower_paths):
            stack_signals.append("React / TypeScript web frontend")
        elif "vue" in corpus or any(p.endswith(".vue") for p in lower_paths):
            stack_signals.append("Vue / TypeScript frontend")
        else:
            stack_signals.append("TypeScript application")
    elif js_count >= 2:
        stack_signals.append("JavaScript / Node.js modules")

    if any("maplibre" in corpus or "civicmap" in p for p in lower_paths):
        stack_signals.append("MapLibre interactive mapping (`CivicMap`)")

    if any("backend/app/main.py" in p for p in lower_paths) or (py_count >= 3 and py_count >= js_count):
        if "fastapi" in corpus or "cors_origins" in corpus or any("backend/app/main.py" in p for p in lower_paths):
            stack_signals.append("Python FastAPI backend (`backend/app/main.py`)")
        elif "django" in corpus or any("manage.py" in p for p in lower_paths):
            stack_signals.append("Python Django backend")
        elif "flask" in corpus:
            stack_signals.append("Python Flask backend")
        else:
            stack_signals.append("Python backend")

    if go_count >= 2 or any(p.endswith("go.mod") for p in lower_paths):
        stack_signals.append("Go backend service")
    if rs_count >= 2 or any(p.endswith("cargo.toml") for p in lower_paths):
        stack_signals.append("Rust (`Cargo.toml`)")
    if java_count >= 2:
        stack_signals.append("Java / Kotlin service" + (" (Spring)" if "spring" in corpus else ""))
    if cs_count >= 2:
        stack_signals.append("C# / .NET")
    if rb_count >= 2:
        stack_signals.append("Ruby" + (" on Rails" if "rails" in corpus else ""))
    if any(lang for lang in synced_languages if lang.lower() not in " ".join(stack_signals).lower()):
        extra_langs = [l for l in synced_languages[:4] if l.lower() not in " ".join(stack_signals).lower()]
        if extra_langs:
            stack_signals.append("Languages: " + ", ".join(extra_langs))

    if any("postgres" in corpus or "sqlalchemy" in corpus or p.endswith(".sql") for p in lower_paths):
        stack_signals.append("PostgreSQL / SQL database")
    if "neo4j" in corpus or "cypher" in corpus:
        stack_signals.append("Neo4j graph database")
    if "redis" in corpus:
        stack_signals.append("Redis cache/queue")
    if any("dockerfile" in p or "docker-compose" in p for p in lower_paths):
        stack_signals.append("Docker deployment setup")
    if any(p.endswith((".tf", ".tfvars")) or "kubernetes" in corpus or "helm" in p for p in lower_paths):
        stack_signals.append("Infrastructure-as-code / Kubernetes")
    if any(".github/workflows/" in p for p in lower_paths):
        stack_signals.append("GitHub Actions automated checks")
    if any("pytest" in corpus or "test_" in p or ".test." in p or ".spec." in p or "tests/" in p for p in lower_paths):
        stack_signals.append("Automated tests")

    # Build human-friendly plain-English summary strictly from real description, themes, pages, PRs & issues
    domain_phrases: list[str] = []
    if github_desc:
        domain_phrases.append(github_desc.rstrip("."))
    elif readme_excerpt:
        cleaned_readme = " ".join(readme_excerpt.split())
        if len(cleaned_readme) > 240:
            cleaned_readme = cleaned_readme[:240].rsplit(" ", 1)[0].rstrip(".,;:") + "..."
        domain_phrases.append(cleaned_readme.rstrip("."))

    capability_notes: list[str] = []
    # Prefer synced GitHub topics first when present (they describe domain mission accurately across any repo)
    for tp in synced_topics[:5]:
        clean_tp = tp.replace("-", " ").strip()
        if clean_tp and len(clean_tp) >= 4 and clean_tp not in " ".join(capability_notes).lower():
            capability_notes.append(clean_tp)

    joined_themes = " | ".join(theme_labels).lower()
    if "attendance" in joined_themes or "qr" in joined_themes or any("checkin" in p for p in lower_paths):
        capability_notes.append("QR-based attendance & check-in")
    if "face verification" in joined_themes or "face matching" in corpus:
        capability_notes.append("face verification checks")
    if any("faculty-dashboard" in p for p in lower_paths) or any("student-dashboard" in p for p in lower_paths):
        capability_notes.append("dedicated student and faculty dashboards with data export")
    if any("civicmap" in p or "complaint" in corpus or "grievance" in corpus for p in lower_paths):
        capability_notes.append("interactive civic issue mapping and complaint validation/triage")
    if "newsify" in (proj.get("name") or "").lower() or "articlecache" in corpus or "nlp_documentation" in corpus:
        capability_notes.append("news aggregation / article caching with NLP helpers")
    if (
        len(capability_notes) < 4
        and ("authentication" in joined_themes or any("login.html" in p for p in lower_paths) or "jwt" in corpus)
    ):
        capability_notes.append("user login and security controls")

    if not capability_notes and theme_labels:
        capability_notes = [t.lower() for t in theme_labels[:4]]

    key_modules = [f["path"] for f in intelligence.get("files_catalog", [])[:8]]
    meaningful_commits = [
        c["first_line"]
        for c in commits
        if c["first_line"] and not c["is_vague"] and not c["first_line"].lower().startswith("merge pull request")
    ][:6]

    return {
        "stack_signals": stack_signals[:8],
        "capability_notes": capability_notes,
        "domain_description": domain_phrases[0] if domain_phrases else None,
        "readme_excerpt": readme_excerpt,
        "synced_topics": synced_topics,
        "directories": [d["directory"] for d in intelligence.get("directory_summary", [])[:6]],
        "themes": theme_labels,
        "key_modules": key_modules,
        "recent_non_vague_highlights": meaningful_commits,
        "pr_summaries": [
            {"number": pr["number"], "state": pr["state"], "title": pr["title"], "body": pr.get("body")}
            for pr in prs[:5]
        ],
        "issue_summaries": [
            {"key": i["issue_key"], "is_closed": i["is_closed"], "status": i["status"], "summary": i["summary"], "description": i.get("description")}
            for i in issues[:6]
        ],
    }


def format_compact_llm_context(
    intelligence: dict[str, Any],
    retrieval: dict[str, Any],
    neo4j_summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Serialize bounded, high-signal project intelligence + targeted matches for LLM prompting."""
    proj = intelligence["project"]
    ov = intelligence["overview"]
    people = intelligence["people"]
    timeline = intelligence["timeline"]
    health = intelligence["health"]
    next_steps = intelligence["next_steps"]
    explorer = intelligence["explorer_graph"]

    targeted: dict[str, Any] = {
        "detected_intents": retrieval["intents"],
        "boundary_flags": {
            "asks_runtime_secret": bool(retrieval.get("asks_runtime_secret")),
            "unmatched_explicit_file": bool(retrieval.get("unmatched_explicit_file")),
            "unmatched_file_tokens": retrieval.get("unmatched_file_tokens", []),
            "missing_files_count": timeline["missing_files_count"],
            "history_may_be_capped": ov["total_commits"] >= 4500,
        },
    }
    if retrieval.get("analytical_result"):
        targeted["analytical_result"] = retrieval["analytical_result"]
    if retrieval["date_filter"]:
        targeted["date_filter"] = retrieval["date_filter"]
    if retrieval["matched_commits"]:
        targeted["matched_commits"] = retrieval["matched_commits"][:8]
    if retrieval["matched_prs"]:
        targeted["matched_prs"] = retrieval["matched_prs"][:8]
    if retrieval["matched_issues"]:
        targeted["matched_issues"] = retrieval["matched_issues"][:8]
    if retrieval["matched_people"]:
        targeted["matched_people"] = [
            {
                "name": p["name"],
                "github_login": p.get("github_login"),
                "aliases": p.get("aliases", []),
                "active_last_30d": p["active_last_30d"],
                "last_active_at": p["last_active_at"],
                "recent_work_summary": p["recent_work_summary"],
                "themes": [t["label"] for t in p.get("themes", [])],
                "prs": p.get("prs", [])[:8],
                "issues": p.get("issues", [])[:8],
                "recent_commits": p.get("recent_commits", [])[:12],
                "total_commits": intelligence["commit_count_by_person"].get(p["id"], 0),
            }
            for p in retrieval["matched_people"]
        ]
    if retrieval["matched_themes"]:
        targeted["matched_themes"] = [
            {
                "label": t["label"],
                "commit_count": t["commit_count"],
                "single_contributor": t["single_contributor"],
                "contributors": [c["name"] for c in t["contributors"]],
                "periods": [
                    {
                        "period": occ["period"],
                        "summary": occ["summary"],
                        "status_note": occ["status_note"],
                        "date_start": occ["date_start"],
                        "date_end": occ["date_end"],
                        "commit_count": occ["commit_count"],
                        "related_prs": occ["related_prs"][:5],
                        "commits": [
                            {"sha": c["short_sha"], "first_line": c["first_line"], "author": c["author_name"], "files": c["changed_files"][:8]}
                            for c in occ["commits"][:8]
                        ],
                    }
                    for occ in t["occurrences"][:6]
                ],
            }
            for t in retrieval["matched_themes"]
        ]
    if retrieval["matched_files"]:
        targeted["matched_files"] = retrieval["matched_files"][:8]
    if retrieval["matched_dirs"]:
        targeted["matched_directories"] = retrieval["matched_dirs"]
    if retrieval["matched_date_commits"]:
        targeted["matched_date_commits"] = [
            {
                "sha": c["short_sha"],
                "first_line": c["first_line"],
                "author": c["author_name"],
                "date": c["committed_date"],
                "theme": c["theme_label"],
                "files": c["clean_files"][:6],
            }
            for c in retrieval["matched_date_commits"][:20]
        ]
    if retrieval["topic_commits"]:
        targeted["keyword_matching_commits"] = [
            {
                "sha": c["short_sha"],
                "message": c["first_line"],
                "author": c["author_name"],
                "date": c["committed_date"],
                "theme": c["theme_label"],
                "files": c["clean_files"][:8],
            }
            for c in retrieval["topic_commits"][:10]
        ]
    if retrieval["topic_prs"]:
        targeted["keyword_matching_prs"] = retrieval["topic_prs"][:6]
    if retrieval["topic_issues"]:
        targeted["keyword_matching_issues"] = retrieval["topic_issues"][:6]
    if retrieval["graph_neighborhoods"]:
        targeted["graph_neighborhoods"] = retrieval["graph_neighborhoods"]

    return {
        "project": proj,
        "overview": {
            "summary": ov["summary"],
            "total_commits": ov["total_commits"],
            "commits_last_7d": ov["commits_last_7d"],
            "recent_commits_30d": ov["recent_commits_30d"],
            "previous_commits_30d": ov["previous_commits_30d"],
            "days_since_last_activity": ov["days_since_last_activity"],
            "last_activity_at": ov["last_activity_at"],
            "active_contributors_30d": ov["active_30d_count"],
            "all_time_contributors": ov["all_time_contributors_count"],
            "merged_identities_count": ov["merged_identities_count"],
            "open_prs": ov["open_prs"],
            "merged_prs": ov["merged_prs"],
            "closed_prs": ov["closed_prs"],
            "open_issues": ov["open_issues"],
            "closed_issues": ov["closed_issues"],
            "timeline_granularity": ov["timeline_granularity"],
            "recent_buckets": ov["recent_buckets"],
            "active_branches": ov["active_branches"][:8],
        },
        "timeline": {
            "total_commits": timeline["total_commits"],
            "other_commits_count": timeline["other_commits_count"],
            "missing_files_count": timeline["missing_files_count"],
            "themes_summary": timeline["themes_summary"][:15],
            "periods_and_gaps": [
                {
                    "kind": it["kind"],
                    "label": it["label"],
                    "start_date": it.get("start_date"),
                    "end_date": it.get("end_date"),
                    "commit_count": it.get("commit_count"),
                    "themes": [
                        {
                            "label": c["label"],
                            "commit_count": c["commit_count"],
                            "summary": c["summary"],
                            "people": [p["name"] for p in c["people"]],
                        }
                        for c in it.get("themes", [])[:8]
                    ]
                    if it.get("kind") == "period"
                    else None,
                }
                for it in timeline.get("items", [])[:16]
            ],
        },
        "people": {
            "note": "Expertise ('who_knows_what') is derived from classified commits only; unclassified commits are excluded.",
            "active_last_30d": [
                {
                    "name": p["name"],
                    "github_login": p.get("github_login"),
                    "aliases": p.get("aliases", []),
                    "last_active_at": p["last_active_at"],
                    "recent_work_summary": p["recent_work_summary"],
                    "themes": [t["label"] for t in p.get("themes", [])],
                    "commit_count": intelligence["commit_count_by_person"].get(p["id"], 0),
                }
                for p in people["active_people"]
            ],
            "earlier_contributors": [
                {
                    "name": p["name"],
                    "github_login": p.get("github_login"),
                    "last_active_at": p["last_active_at"],
                    "themes": [t["label"] for t in p.get("themes", [])],
                    "commit_count": intelligence["commit_count_by_person"].get(p["id"], 0),
                }
                for p in people["earlier_people"][:15]
            ],
            "who_knows_what": [
                {
                    "theme": w["label"],
                    "single_contributor": w["single_contributor"],
                    "people": [p["name"] for p in w["people"]],
                }
                for w in people["who_knows_what"][:15]
            ],
            "uncertain_identity_matches": people["uncertain_identity_matches"],
        },
        "github_health": {
            "default_branch": health["default_branch"],
            "summary": health["summary"],
            "counts": health["counts"],
            "missing_notes": health["missing_notes"],
            "checks": [
                {
                    "id": c["id"],
                    "title": c["title"],
                    "status": c["status"],
                    "metric_summary": c["metric_summary"],
                    "why_it_matters": c["why_it_matters"],
                    "suggested_fix": c["suggested_fix"],
                    "evidence_total": c.get("evidence_total", len(c.get("evidence", []))),
                    "evidence_sample": c.get("evidence", [])[:5],
                }
                for c in health["cards"]
            ],
        },
        "next_steps": {
            "summary": next_steps["summary"],
            "counts": next_steps["counts"],
            "suggestions": next_steps["suggestions"],
        },
        "top_hotspots": intelligence["files_catalog"][:10],
        "top_directories": intelligence["directory_summary"][:8],
        "pull_requests_recent": [
            {
                "number": pr["number"],
                "title": pr["title"],
                "state": pr["state"],
                "author": pr["author_name"],
                "base_branch": pr["base_branch"],
                "head_branch": pr["head_branch"],
                "review_count": pr["review_count"],
                "themes": pr["themes"],
            }
            for pr in intelligence["prs_catalog"][:15]
        ],
        "issues_summary_sample": [
            {
                "issue_key": i["issue_key"],
                "summary": i["summary"],
                "status": i["status"],
                "priority": i["priority"],
                "assignee": i["assignee"],
                "is_closed": i["is_closed"],
                "source": i["source"],
            }
            for i in intelligence["issues_catalog"][:20]
        ],
        "explorer_graph_counts": explorer["counts"],
        "coverage": {
            "synced_commits": ov["total_commits"],
            "missing_files_count": timeline["missing_files_count"],
            "files_indexed_count": len(intelligence["files_catalog"]),
            "history_may_be_capped": ov["total_commits"] >= 4500,
            "jira_issues_count": sum(
                1 for i in intelligence["issues_catalog"] if i.get("source") == "jira"
            ),
            "github_issues_count": sum(
                1 for i in intelligence["issues_catalog"] if i.get("source") != "jira"
            ),
            "synced_at": proj["synced_at"],
        },
        "neo4j_graph": {
            "available": bool(neo4j_summary.get("neo4j_available")) if neo4j_summary else False,
            "total_nodes": neo4j_summary.get("total_nodes", 0) if neo4j_summary else 0,
            "total_relationships": neo4j_summary.get("total_relationships", 0) if neo4j_summary else 0,
            "relationships_by_type": neo4j_summary.get("relationships_by_type", {}) if neo4j_summary else {},
            "sprints": neo4j_summary.get("sprints", []) if neo4j_summary else [],
            "cochange_pairs": (
                (neo4j_summary.get("cochange_pairs") or [])[:8]
                if neo4j_summary and neo4j_summary.get("cochange_pairs")
                else intelligence.get("coupling", {}).get("top_pairs", [])[:8]
            ),
        },
        "developer_collaboration": intelligence["collaborations"][:8],
        "targeted_query_results": targeted,
    }
