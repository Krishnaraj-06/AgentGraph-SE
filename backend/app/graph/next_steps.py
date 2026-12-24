"""
View 5 (Next Steps) deterministic, evidence-backed suggestion engine.

Rules enforced here:
- Uses only real evidence from GitHub Health, People, Timeline, PRs, and Issues.
- Up to 5 suggestions, ordered by priority (High -> Medium -> Low) and rule impact;
  returns fewer than 5 when evidence is weak or checks are clean.
- Merges overlapping suggestions (e.g. direct pushes + unreviewed PRs + unprotected default branch).
- Unknown data can suggest how to get access, never claim a repository problem.
- 'Done' does not verify remediation; tracks synced_at_snapshot so rechecks occur after the next sync.
- Never invents deadlines/features and never blames individuals.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.graph.insights import _ensure_utc, pluralize

MAX_SUGGESTIONS = 5
PRIORITY_ORDER = {"High": 0, "Medium": 1, "Low": 2}
SECURITY_ISSUE_KEYWORDS = (
    "security",
    "vulnerability",
    "cve",
    "auth",
    "jwt",
    "cors",
    "multer",
    "xss",
    "csrf",
    "injection",
)


def _attach_decision_state(
    suggestion: dict[str, Any],
    decisions_by_id: dict[str, Any],
    project_synced_at: datetime | None,
) -> dict[str, Any]:
    dec = decisions_by_id.get(suggestion["id"])
    if not dec:
        return {
            **suggestion,
            "user_status": "active",
            "needs_recheck": False,
            "verification_note": None,
        }

    status = dec.status
    snap = getattr(dec, "synced_at_snapshot", None)
    synced_after_done = bool(
        project_synced_at is not None
        and snap is not None
        and _ensure_utc(project_synced_at) > _ensure_utc(snap)
    )

    if status == "done":
        note = (
            "Still detected after a newer repository sync — verify on GitHub or undo."
            if synced_after_done
            else "Marked done (unverified). Will be rechecked after the next repository sync."
        )
    else:
        note = "Dismissed for this repository."

    return {
        **suggestion,
        "user_status": status,
        "needs_recheck": synced_after_done if status == "done" else False,
        "verification_note": note,
    }


def build_next_steps(
    *,
    project_id: str,
    project_name: str,
    github_repo: str | None,
    project_synced_at: datetime | None,
    health: dict[str, Any],
    people: dict[str, Any],
    timeline: dict[str, Any],
    prs: list[Any],
    issues: list[Any],
    decisions: list[Any] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """
    Generate up to 5 actionable, prioritized Next Step suggestions strictly from real
    GitHub Health, People, Timeline, PR, and Issue evidence.
    """
    ref_now = _ensure_utc(now or datetime.now(timezone.utc))
    repo_url_base = f"https://github.com/{github_repo}" if github_repo else None
    default_branch = health.get("default_branch") or "default branch"
    cards_by_id = {c["id"]: c for c in health.get("cards", [])}

    candidates: list[dict[str, Any]] = []

    # ── Rule 1 (Merged): PR Review Gate + Direct Pushes + Unprotected Default Branch ──
    direct_card = cards_by_id.get("direct-pushes")
    review_card = cards_by_id.get("unreviewed-prs")
    prot_card = cards_by_id.get("branch-protection")

    direct_bad = direct_card and direct_card["status"] == "needs_attention"
    review_bad = review_card and review_card["status"] == "needs_attention"
    prot_bad = prot_card and prot_card["status"] == "needs_attention"

    if direct_bad or review_bad or prot_bad:
        reasons: list[str] = []
        evidence_links: list[dict[str, Any]] = [
            {"label": "Inspect GitHub Health", "view": "health", "url": None}
        ]
        if direct_bad:
            reasons.append(direct_card["metric_summary"].rstrip("."))
            for ev in direct_card.get("evidence", [])[:2]:
                if ev.get("url"):
                    evidence_links.append({"label": ev["label"], "view": None, "url": ev["url"]})
        if review_bad:
            reasons.append(review_card["metric_summary"].rstrip("."))
            for ev in review_card.get("evidence", [])[:2]:
                if ev.get("url"):
                    evidence_links.append({"label": ev["label"], "view": None, "url": ev["url"]})
        if prot_bad:
            reasons.append(prot_card["metric_summary"].rstrip("."))

        if repo_url_base:
            evidence_links.append(
                {
                    "label": "Open branch protection settings",
                    "view": None,
                    "url": f"{repo_url_base}/settings/branches",
                }
            )

        if (direct_bad and review_bad) or prot_bad:
            action = f"Require pull requests and at least 1 review before merging to '{default_branch}'"
        elif direct_bad:
            action = f"Route changes to '{default_branch}' through pull requests instead of direct pushes"
        else:
            action = f"Require at least 1 peer review before merging pull requests into '{default_branch}'"

        is_high = bool(
            (direct_bad and review_bad)
            or prot_bad
            or (direct_bad and len(direct_card.get("evidence", [])) >= 5)
            or (review_bad and len(review_card.get("evidence", [])) >= 2)
        )
        priority = "High" if is_high else "Medium"

        candidates.append(
            {
                "id": "pr-review-gate",
                "rule_order": 1,
                "action": action,
                "why_it_matters": (
                    f"Peer reviews and pull requests catch issues before changes land on '{default_branch}'."
                ),
                "priority": priority,
                "priority_reason": " ".join(f"{r}." for r in reasons),
                "effort": "Small",
                "effort_label": "Small (estimate)",
                "evidence_links": evidence_links[:4],
                "sources": [
                    s
                    for s, cond in (
                        ("Direct pushes", direct_bad),
                        ("Unreviewed PRs", review_bad),
                        ("Branch protection", prot_bad),
                    )
                    if cond
                ],
            }
        )

    # ── Rule 2: Open Pull Requests & Open Issues ──────────────────────────────────────
    open_prs = [pr for pr in prs if pr.state == "open"]
    open_issues = [iss for iss in issues if not iss.is_closed]

    if open_prs or open_issues:
        has_security_or_stale_pr = False
        ev_links: list[dict[str, Any]] = []
        detail_parts: list[str] = []

        if open_prs:
            oldest_age = max(
                (ref_now - _ensure_utc(pr.created_at)).days for pr in open_prs
            )
            if oldest_age >= 14:
                has_security_or_stale_pr = True
            detail_parts.append(
                f"{pluralize(len(open_prs), 'open PR')} (oldest {pluralize(oldest_age, 'day')} old)"
            )
            for pr in open_prs[:2]:
                ev_links.append(
                    {
                        "label": f"PR #{pr.number}: {pr.title[:70]}",
                        "view": None,
                        "url": f"{repo_url_base}/pull/{pr.number}" if repo_url_base else None,
                    }
                )

        if open_issues:
            sec_issues = [
                iss
                for iss in open_issues
                if any(
                    kw in f"{iss.summary} {getattr(iss, 'description', '') or ''}".lower()
                    for kw in SECURITY_ISSUE_KEYWORDS
                )
            ]
            if sec_issues:
                has_security_or_stale_pr = True
            detail_parts.append(
                f"{pluralize(len(open_issues), 'open issue')}"
                + (f" ({len(sec_issues)} security-related)" if sec_issues else "")
            )
            target_issues = sec_issues or open_issues
            for iss in target_issues[:2]:
                ev_links.append(
                    {
                        "label": f"Issue {iss.issue_key}: {iss.summary[:70]}",
                        "view": None,
                        "url": getattr(iss, "url", None),
                    }
                )

        ev_links.append({"label": "View Overview", "view": "overview", "url": None})

        if open_prs and open_issues:
            action = f"Review {pluralize(len(open_prs), 'open PR')} and triage {pluralize(len(open_issues), 'open issue')}"
        elif open_prs:
            action = f"Review and resolve {pluralize(len(open_prs), 'open pull request')}"
        else:
            action = f"Address {pluralize(len(open_issues), 'open issue')}"

        priority = "High" if has_security_or_stale_pr else "Medium"
        effort = "Medium" if (len(open_issues) > 0 or len(open_prs) >= 2) else "Small"

        candidates.append(
            {
                "id": "open-prs-issues",
                "rule_order": 2,
                "action": action,
                "why_it_matters": "Unresolved pull requests and open security or bug issues leave known work unfinished.",
                "priority": priority,
                "priority_reason": f"Found {', '.join(detail_parts)} in synced repository records.",
                "effort": effort,
                "effort_label": f"{effort} (estimate)",
                "evidence_links": ev_links[:4],
                "sources": [s for s, c in (("Open PRs", bool(open_prs)), ("Open Issues", bool(open_issues))) if c],
            }
        )

    # ── Rule 3: Unlock Unknown Data / Missing GitHub Access (Never claims a problem) ──
    unknown_cards = [c for c in health.get("cards", []) if c["status"] == "unknown"]
    missing_files_count = int(timeline.get("missing_files_count") or 0)

    prot_unknown_forbidden = (
        prot_card is not None
        and prot_card["status"] == "unknown"
        and "403" in prot_card.get("metric_summary", "")
    )
    branches_unknown = any(
        c["id"] == "stale-branches" and c["status"] == "unknown" for c in unknown_cards
    )

    if prot_unknown_forbidden or branches_unknown or missing_files_count >= 10:
        acc_links: list[dict[str, Any]] = []
        acc_reasons: list[str] = []
        if prot_unknown_forbidden:
            action = "Grant 'Administration: Read' permission on your GitHub token"
            why = "Classic branch protection rules cannot be verified without this read-only permission."
            acc_reasons.append(prot_card["metric_summary"].rstrip("."))
            acc_links.append({"label": "Check GitHub Health", "view": "health", "url": None})
            if repo_url_base:
                acc_links.append(
                    {
                        "label": "GitHub branch settings",
                        "view": None,
                        "url": f"{repo_url_base}/settings/branches",
                    }
                )
            priority = "Medium"
        elif branches_unknown:
            action = "Reconnect a valid GitHub token to inspect branches and protection"
            why = "Live branch comparisons and protection rules stay Unknown without valid repository access."
            acc_reasons.append("Branch and protection endpoints could not be reached with the current token.")
            acc_links.append({"label": "Check GitHub Health", "view": "health", "url": None})
            priority = "Medium"
        else:
            action = f"Fetch changed files for {pluralize(missing_files_count, 'older commit')} on Timeline"
            why = "Complete changed-file lists improve feature grouping without guessing from commit titles."
            acc_reasons.append(
                f"{pluralize(missing_files_count, 'commit')} still have missing changed-file lists."
            )
            acc_links.append({"label": "Open Timeline backfill", "view": "timeline", "url": None})
            priority = "Low"

        candidates.append(
            {
                "id": "unlock-unknown-access",
                "rule_order": 3,
                "action": action,
                "why_it_matters": why,
                "priority": priority,
                "priority_reason": " ".join(f"{r}." for r in acc_reasons),
                "effort": "Small",
                "effort_label": "Small (estimate)",
                "evidence_links": acc_links[:3],
                "sources": ["GitHub Access"],
            }
        )

    # ── Rule 4: Share Knowledge on Single-Contributor Areas (No blaming) ──────────────
    single_areas = [
        item for item in people.get("who_knows_what", []) if item.get("single_contributor")
    ]
    total_themes = len(people.get("who_knows_what", []))
    if single_areas and total_themes >= 1:
        area_names = [a["label"] for a in single_areas[:3]]
        more = f" (+{len(single_areas) - 3} more)" if len(single_areas) > 3 else ""
        priority = "Medium" if len(single_areas) >= 3 else "Low"

        candidates.append(
            {
                "id": "share-single-contributor-areas",
                "rule_order": 4,
                "action": f"Schedule short walkthroughs for {pluralize(len(single_areas), 'single-contributor area')}",
                "why_it_matters": "Sharing context reduces bus-factor risk so more than one person can maintain key features.",
                "priority": priority,
                "priority_reason": (
                    f"{pluralize(len(single_areas), 'classified feature area')} currently have a single contributor: "
                    f"{', '.join(area_names)}{more}."
                ),
                "effort": "Medium",
                "effort_label": "Medium (estimate)",
                "evidence_links": [{"label": "View Who knows what", "view": "people", "url": None}],
                "sources": ["People"],
            }
        )

    # ── Rule 5: Clean Up Stale Unmerged Branches ──────────────────────────────────────
    stale_card = cards_by_id.get("stale-branches")
    if stale_card and stale_card["status"] == "needs_attention":
        stale_ev = stale_card.get("evidence", [])
        stale_links: list[dict[str, Any]] = [
            {"label": "Inspect stale branches", "view": "health", "url": None}
        ]
        for ev in stale_ev[:2]:
            if ev.get("url"):
                stale_links.append({"label": f"Branch: {ev['label']}", "view": None, "url": ev["url"]})
        priority = "Medium" if len(stale_ev) >= 2 else "Low"

        candidates.append(
            {
                "id": "clean-stale-branches",
                "rule_order": 5,
                "action": f"Merge or archive {pluralize(len(stale_ev), 'stale unmerged branch', 'stale unmerged branches')}",
                "why_it_matters": "Closing inactive branches keeps the repository clear about what work is still active.",
                "priority": priority,
                "priority_reason": stale_card["metric_summary"],
                "effort": "Small",
                "effort_label": "Small (estimate)",
                "evidence_links": stale_links[:3],
                "sources": ["GitHub Health"],
            }
        )

    # ── Rule 6: Improve Commit Message Clarity (Only when evidence is strong >= 15%) ──
    vague_card = cards_by_id.get("vague-commits")
    if vague_card and vague_card["status"] == "needs_attention":
        total_c = int(timeline.get("total_commits") or 0)
        vague_c = len(vague_card.get("evidence", []))
        vague_pct = (vague_c / total_c * 100) if total_c > 0 else 0.0
        if vague_c >= 3 and vague_pct >= 15.0:
            vague_links: list[dict[str, Any]] = [
                {"label": "View vague commits", "view": "health", "url": None}
            ]
            other_count = int(timeline.get("other_commits_count") or 0)
            if other_count > 0:
                vague_links.append({"label": "View Other commits on Timeline", "view": "timeline", "url": None})
            for ev in vague_card.get("evidence", [])[:1]:
                if ev.get("url"):
                    vague_links.append({"label": f"Example: {ev['label'][:50]}", "view": None, "url": ev["url"]})

            priority = "Medium" if vague_pct >= 25.0 and vague_c >= 10 else "Low"
            candidates.append(
                {
                    "id": "improve-commit-messages",
                    "rule_order": 6,
                    "action": "Write short descriptive commit messages that state what changed and why",
                    "why_it_matters": "Clear commit titles make Timeline grouping accurate and speed up debugging.",
                    "priority": priority,
                    "priority_reason": vague_card["metric_summary"],
                    "effort": "Small",
                    "effort_label": "Small (estimate)",
                    "evidence_links": vague_links[:3],
                    "sources": ["GitHub Health", "Timeline"],
                }
            )

    # ── Rule 7: Confirm Possible Duplicate Contributor Identities ───────────────────────
    uncertain_matches = people.get("uncertain_identity_matches") or []
    if uncertain_matches:
        candidates.append(
            {
                "id": "confirm-duplicate-identities",
                "rule_order": 7,
                "action": f"Confirm or separate {pluralize(len(uncertain_matches), 'possible duplicate contributor match')}",
                "why_it_matters": "Resolving older local Git aliases keeps contributor history and expertise accurate across views.",
                "priority": "Low",
                "priority_reason": (
                    f"{uncertain_matches[0]['primary_name']} and {uncertain_matches[0]['secondary_name']} share similar name tokens without a linked login."
                ),
                "effort": "Small",
                "effort_label": "Small (estimate)",
                "evidence_links": [{"label": "Resolve on People tab", "view": "people", "url": None}],
                "sources": ["People"],
            }
        )

    # Prioritize High -> Medium -> Low, breaking ties by deterministic rule impact, cap at 5
    candidates.sort(key=lambda s: (PRIORITY_ORDER[s["priority"]], s["rule_order"]))
    selected = candidates[:MAX_SUGGESTIONS]

    decisions_by_id = {d.suggestion_id: d for d in (decisions or [])}
    suggestions_out = [
        _attach_decision_state(
            {k: v for k, v in item.items() if k != "rule_order"},
            decisions_by_id,
            project_synced_at,
        )
        for item in selected
    ]

    active_count = sum(1 for s in suggestions_out if s["user_status"] == "active")
    done_count = sum(1 for s in suggestions_out if s["user_status"] == "done")
    dismissed_count = sum(1 for s in suggestions_out if s["user_status"] == "dismissed")

    if not suggestions_out:
        summary = f"No urgent follow-up actions detected from current repository evidence for {project_name}."
    elif active_count == 0:
        summary = (
            f"All {pluralize(len(suggestions_out), 'current suggestion')} for {project_name} "
            f"are marked done or dismissed. Recheck after the next repository sync."
        )
    else:
        top_p = suggestions_out[0]["priority"]
        summary = (
            f"{pluralize(active_count, 'suggested next step')} for {project_name} "
            f"(highest priority: {top_p}), derived strictly from repository evidence."
        )

    return {
        "project_id": project_id,
        "project_name": project_name,
        "github_repo": github_repo,
        "synced_at": _ensure_utc(project_synced_at).isoformat() if project_synced_at else None,
        "summary": summary,
        "counts": {
            "total": len(suggestions_out),
            "active": active_count,
            "done": done_count,
            "dismissed": dismissed_count,
        },
        "suggestions": suggestions_out,
    }
