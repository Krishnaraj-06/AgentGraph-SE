"""
View 4 (GitHub Health) repository hygiene analytics.

Rules enforced here:
- Five concrete checks:
  1. Direct pushes to the default branch vs. changes through PRs (never counts squash/rebase merges as direct pushes)
  2. PRs merged without any review
  3. Stale branches (unmerged, no commits for 30+ days)
  4. Default branch protection (classic rules and rulesets)
  5. Vague commit messages
- Missing data or GitHub token permissions ALWAYS yields status="unknown", never "good" or "needs_attention".
- Cards needing attention are ordered first, then unknown, then good.
- No overall score, and never blames or ranks individual contributors.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

from app.graph.insights import _ensure_utc, pluralize
from app.graph.timeline import is_vague_message

STALE_BRANCH_DAYS = 30
PR_REF_IN_COMMIT_RE = re.compile(
    r"(?:merge pull request #(\d+)|\(\s*#(\d+)\s*\))",
    re.IGNORECASE,
)

STATUS_ORDER = {
    "needs_attention": 0,
    "unknown": 1,
    "good": 2,
}

STATUS_LABELS = {
    "good": "Good",
    "needs_attention": "Needs attention",
    "unknown": "Unknown",
}


def _norm_msg_key(message: str | None) -> str:
    if not message:
        return ""
    first_line = message.strip().splitlines()[0].strip().lower()
    return re.sub(r"\s+", " ", first_line)


def _format_date_range(dates: list[datetime]) -> str:
    if not dates:
        return "no synced dates"
    earliest = min(dates)
    latest = max(dates)
    if earliest.date() == latest.date():
        return earliest.strftime("%b %d, %Y")
    return f"{earliest.strftime('%b %d, %Y')} – {latest.strftime('%b %d, %Y')}"


def _dedup_commits(commits: list[Any]) -> list[Any]:
    dedup: dict[str, Any] = {}
    for c in commits:
        existing = dedup.get(c.sha)
        if existing is None:
            dedup[c.sha] = c
        else:
            existing_score = (1 if getattr(existing, "changed_files", None) else 0) + (
                1 if getattr(existing, "on_default_branch", None) else 0
            )
            new_score = (1 if getattr(c, "changed_files", None) else 0) + (
                1 if getattr(c, "on_default_branch", None) else 0
            )
            if new_score > existing_score:
                dedup[c.sha] = c
    return sorted(dedup.values(), key=lambda c: _ensure_utc(c.committed_at), reverse=True)


def _check_direct_pushes(
    *,
    github_repo: str | None,
    default_branch: str | None,
    commits: list[Any],
    prs: list[Any],
    live_github: dict[str, Any],
) -> dict[str, Any]:
    repo_url_base = f"https://github.com/{github_repo}" if github_repo else None
    why = "Direct pushes bypass pull request discussions, automated checks, and peer review."
    fix = (
        f"Require pull requests before merging to '{default_branch}' in repository settings."
        if default_branch
        else "Require pull requests before merging to the default branch."
    )

    if not github_repo or not default_branch or not commits:
        return {
            "id": "direct-pushes",
            "title": "Direct pushes to default branch",
            "status": "unknown",
            "status_label": STATUS_LABELS["unknown"],
            "why_it_matters": why,
            "metric_summary": (
                "Not enough synced commit or default branch metadata to distinguish direct pushes from PR merges."
            ),
            "evidence": [],
            "suggested_fix": "Sync this repository with a valid GitHub token so default-branch commits and PR merge commits are recorded.",
        }

    live_default_shas: set[str] | None = live_github.get("default_branch_shas")
    if live_default_shas is not None:
        default_commits = [c for c in commits if c.sha in live_default_shas]
    else:
        marked = [c for c in commits if getattr(c, "on_default_branch", None) is True]
        if not marked:
            return {
                "id": "direct-pushes",
                "title": "Direct pushes to default branch",
                "status": "unknown",
                "status_label": STATUS_LABELS["unknown"],
                "why_it_matters": why,
                "metric_summary": (
                    f"Could not verify which commits are on '{default_branch}' without live GitHub access or a fresh sync."
                ),
                "evidence": [],
                "suggested_fix": "Reconnect or refresh your GitHub token and run Sync to inspect default-branch commit history.",
            }
        default_commits = marked

    if not default_commits:
        return {
            "id": "direct-pushes",
            "title": "Direct pushes to default branch",
            "status": "unknown",
            "status_label": STATUS_LABELS["unknown"],
            "why_it_matters": why,
            "metric_summary": f"No commits recorded on '{default_branch}' yet.",
            "evidence": [],
            "suggested_fix": fix,
        }

    # Gather all PR commit SHAs, merge/squash commit SHAs, PR numbers, and rebase signatures
    pr_commit_shas_all: set[str] = set()
    pr_merge_shas: set[str] = set()
    known_pr_numbers: set[int] = set()
    live_pr_details: dict[int, dict[str, Any]] = live_github.get("pr_details") or {}
    rebase_signatures: list[tuple[str, str, datetime]] = []

    for pr in prs:
        known_pr_numbers.add(pr.number)
        live_info = live_pr_details.get(pr.number) or {}

        merge_sha = live_info.get("merge_commit_sha") or getattr(pr, "merge_commit_sha", None)
        if merge_sha:
            pr_merge_shas.add(merge_sha)

        shas_raw = getattr(pr, "commit_shas", None)
        if live_info.get("commit_shas"):
            pr_commit_shas_all.update(live_info["commit_shas"])
        elif shas_raw:
            try:
                pr_commit_shas_all.update(json.loads(shas_raw))
            except Exception:
                pass

        # Signatures for rebase-merged commits (new SHAs on default branch matching PR commit titles/authors)
        pr_end_dt = _ensure_utc(pr.merged_at or pr.updated_at or pr.created_at)
        for msg_key, author_key in live_info.get("commit_signatures", []):
            if msg_key:
                rebase_signatures.append((msg_key, author_key, pr_end_dt))

    direct_pushes: list[Any] = []
    via_pr_commits: list[Any] = []

    for c in default_commits:
        is_via_pr = False
        if c.sha in pr_commit_shas_all or c.sha in pr_merge_shas:
            is_via_pr = True
        else:
            first_line = (c.message or "").splitlines()[0].strip() if c.message else ""
            for m in PR_REF_IN_COMMIT_RE.finditer(first_line):
                num_str = next((g for g in m.groups() if g), None)
                if num_str and int(num_str) in known_pr_numbers:
                    is_via_pr = True
                    break

            if not is_via_pr and rebase_signatures:
                c_msg_key = _norm_msg_key(c.message)
                c_author_email = (getattr(c, "author_email", None) or "").strip().lower()
                c_author_name = (getattr(c, "author_name", None) or "").strip().lower()
                c_dt = _ensure_utc(c.committed_at)
                for sig_msg, sig_author, pr_end_dt in rebase_signatures:
                    if sig_msg != c_msg_key:
                        continue
                    # Rebased commits keep original author and commit title and land on/before merge time
                    if (
                        not sig_author
                        or sig_author in (c_author_email, c_author_name)
                    ) and abs((pr_end_dt - c_dt).days) <= 90:
                        is_via_pr = True
                        break

        if is_via_pr:
            via_pr_commits.append(c)
        else:
            direct_pushes.append(c)

    period_label = _format_date_range([_ensure_utc(c.committed_at) for c in default_commits])
    total = len(default_commits)
    direct_count = len(direct_pushes)
    pr_count = len(via_pr_commits)

    if direct_count == 0:
        return {
            "id": "direct-pushes",
            "title": "Direct pushes to default branch",
            "status": "good",
            "status_label": STATUS_LABELS["good"],
            "why_it_matters": why,
            "metric_summary": (
                f"0 of {pluralize(total, 'commit')} pushed directly to '{default_branch}'; "
                f"{pluralize(pr_count, 'commit')} arrived through pull requests ({period_label})."
            ),
            "evidence": [],
            "suggested_fix": "Keep requiring pull requests on your default branch.",
        }

    evidence = [
        {
            "label": (c.message or "(no commit message)").splitlines()[0][:100],
            "detail": f"Direct commit {c.sha[:7]} on {default_branch}",
            "date": _ensure_utc(c.committed_at).date().isoformat(),
            "url": f"{repo_url_base}/commit/{c.sha}" if repo_url_base else None,
        }
        for c in direct_pushes
    ]

    return {
        "id": "direct-pushes",
        "title": "Direct pushes to default branch",
        "status": "needs_attention",
        "status_label": STATUS_LABELS["needs_attention"],
        "why_it_matters": why,
        "metric_summary": (
            f"{pluralize(direct_count, 'commit')} of {total} pushed directly to '{default_branch}' "
            f"vs. {pluralize(pr_count, 'commit')} through PRs ({period_label})."
        ),
        "evidence": evidence,
        "suggested_fix": fix,
    }


def _check_unreviewed_prs(
    *,
    github_repo: str | None,
    default_branch: str | None,
    prs: list[Any],
    live_github: dict[str, Any],
) -> dict[str, Any]:
    repo_url_base = f"https://github.com/{github_repo}" if github_repo else None
    target_branch_label = f"'{default_branch}'" if default_branch else "the default branch"
    why = f"Code reviews catch bugs early and spread shared knowledge before changes reach {target_branch_label}."
    fix = "Turn on 'Require at least 1 approving review' before merging pull requests."

    merged_prs = [pr for pr in prs if pr.state == "merged"]
    if not merged_prs:
        return {
            "id": "unreviewed-prs",
            "title": "PRs merged without review",
            "status": "unknown",
            "status_label": STATUS_LABELS["unknown"],
            "why_it_matters": why,
            "metric_summary": "Missing data: no merged pull requests are recorded in this repository yet.",
            "evidence": [],
            "suggested_fix": f"Open and merge changes via pull requests targeting {target_branch_label} with at least one peer review.",
        }

    live_pr_details: dict[int, dict[str, Any]] = live_github.get("pr_details") or {}
    unreviewed: list[Any] = []
    dates: list[datetime] = []

    for pr in merged_prs:
        live_info = live_pr_details.get(pr.number) or {}
        review_count = (
            live_info["review_count"]
            if "review_count" in live_info
            else getattr(pr, "review_count", None)
        )
        if review_count is None:
            return {
                "id": "unreviewed-prs",
                "title": "PRs merged without review",
                "status": "unknown",
                "status_label": STATUS_LABELS["unknown"],
                "why_it_matters": why,
                "metric_summary": "Review counts could not be verified for merged pull requests.",
                "evidence": [],
                "suggested_fix": "Refresh the GitHub connection and run Sync to verify PR reviews.",
            }
        dt = _ensure_utc(pr.merged_at or pr.updated_at or pr.created_at)
        dates.append(dt)
        if review_count == 0:
            unreviewed.append((pr, dt))

    period_label = _format_date_range(dates)
    total_merged = len(merged_prs)

    if not unreviewed:
        return {
            "id": "unreviewed-prs",
            "title": "PRs merged without review",
            "status": "good",
            "status_label": STATUS_LABELS["good"],
            "why_it_matters": why,
            "metric_summary": f"0 of {pluralize(total_merged, 'merged PR')} merged without a review ({period_label}).",
            "evidence": [],
            "suggested_fix": "Keep requiring peer reviews before merging pull requests.",
        }

    unreviewed.sort(key=lambda pair: pair[1], reverse=True)
    evidence = [
        {
            "label": f"PR #{pr.number}: {pr.title[:90]}",
            "detail": "0 recorded reviews before merge",
            "date": dt.date().isoformat(),
            "url": f"{repo_url_base}/pull/{pr.number}" if repo_url_base else None,
        }
        for pr, dt in unreviewed
    ]

    return {
        "id": "unreviewed-prs",
        "title": "PRs merged without review",
        "status": "needs_attention",
        "status_label": STATUS_LABELS["needs_attention"],
        "why_it_matters": why,
        "metric_summary": (
            f"{pluralize(len(unreviewed), 'merged PR')} of {total_merged} merged with 0 reviews ({period_label})."
        ),
        "evidence": evidence,
        "suggested_fix": fix,
    }


def _check_stale_branches(
    *,
    github_repo: str | None,
    default_branch: str | None,
    live_github: dict[str, Any],
    now: datetime,
) -> dict[str, Any]:
    why = "Old unmerged branches accumulate forgotten work and make it harder to know what is still active."
    fix = "Review stale branches and either open a PR to merge them or delete abandoned branches."

    branches = live_github.get("branches")
    if not github_repo or not default_branch or branches is None:
        return {
            "id": "stale-branches",
            "title": "Stale unmerged branches",
            "status": "unknown",
            "status_label": STATUS_LABELS["unknown"],
            "why_it_matters": why,
            "metric_summary": (
                live_github.get("branches_reason")
                or "Branch history could not be inspected from GitHub."
            ),
            "evidence": [],
            "suggested_fix": "Ensure an active GitHub token with repository read access is connected.",
        }

    non_default = [b for b in branches if b["name"] != default_branch]
    if not non_default:
        return {
            "id": "stale-branches",
            "title": "Stale unmerged branches",
            "status": "good",
            "status_label": STATUS_LABELS["good"],
            "why_it_matters": why,
            "metric_summary": f"0 stale branches (only default branch '{default_branch}' exists).",
            "evidence": [],
            "suggested_fix": "Keep cleaning up feature branches after pull requests merge.",
        }

    stale: list[dict[str, Any]] = []
    for b in non_default:
        ahead_by = b.get("ahead_by")
        tip_at_raw = b.get("last_commit_at")
        if ahead_by is None or not tip_at_raw:
            return {
                "id": "stale-branches",
                "title": "Stale unmerged branches",
                "status": "unknown",
                "status_label": STATUS_LABELS["unknown"],
                "why_it_matters": why,
                "metric_summary": "Could not compare all branches against the default branch.",
                "evidence": [],
                "suggested_fix": "Wait if GitHub rate limits are low and refresh the check.",
            }
        tip_dt = _ensure_utc(
            datetime.fromisoformat(tip_at_raw.replace("Z", "+00:00"))
            if isinstance(tip_at_raw, str)
            else tip_at_raw
        )
        age_days = max(0, (now - tip_dt).days)
        if ahead_by > 0 and age_days >= STALE_BRANCH_DAYS:
            stale.append(
                {
                    "name": b["name"],
                    "ahead_by": ahead_by,
                    "age_days": age_days,
                    "date": tip_dt.date().isoformat(),
                    "url": b.get("url"),
                }
            )

    if not stale:
        return {
            "id": "stale-branches",
            "title": "Stale unmerged branches",
            "status": "good",
            "status_label": STATUS_LABELS["good"],
            "why_it_matters": why,
            "metric_summary": (
                f"0 stale unmerged branches across {pluralize(len(non_default), 'non-default branch', 'non-default branches')} (30+ day window)."
            ),
            "evidence": [],
            "suggested_fix": "Keep deleting feature branches once merged.",
        }

    stale.sort(key=lambda item: item["age_days"], reverse=True)
    evidence = [
        {
            "label": item["name"],
            "detail": (
                f"Unmerged ({pluralize(item['ahead_by'], 'commit')} ahead of {default_branch}) · "
                f"no commits for {pluralize(item['age_days'], 'day')}"
            ),
            "date": item["date"],
            "url": item["url"],
        }
        for item in stale
    ]

    return {
        "id": "stale-branches",
        "title": "Stale unmerged branches",
        "status": "needs_attention",
        "status_label": STATUS_LABELS["needs_attention"],
        "why_it_matters": why,
        "metric_summary": (
            f"{pluralize(len(stale), 'unmerged branch', 'unmerged branches')} with no commits for 30+ days "
            f"(checked {pluralize(len(non_default), 'branch', 'branches')})."
        ),
        "evidence": evidence,
        "suggested_fix": fix,
    }


def _check_branch_protection(
    *,
    github_repo: str | None,
    default_branch: str | None,
    live_github: dict[str, Any],
) -> dict[str, Any]:
    why = "Branch protection prevents accidental force-pushes and enforces pull request checks on the default branch."
    fix = (
        f"Add a branch protection rule or ruleset for '{default_branch}' in GitHub Settings → Branches / Rules."
        if default_branch
        else "Enable branch protection rules or rulesets on your default branch."
    )
    settings_url = f"https://github.com/{github_repo}/settings/branches" if github_repo else None

    classic = live_github.get("classic_protection")
    rules = live_github.get("branch_rules")
    branches = live_github.get("branches") or []
    branch_flag = next(
        (b.get("protected") for b in branches if b["name"] == default_branch),
        None,
    )

    if not github_repo or not default_branch or not classic or not rules:
        return {
            "id": "branch-protection",
            "title": "Default branch protection",
            "status": "unknown",
            "status_label": STATUS_LABELS["unknown"],
            "why_it_matters": why,
            "metric_summary": "Missing GitHub connection or repository permissions: could not inspect branch protection rules or rulesets.",
            "evidence": [],
            "suggested_fix": "Reconnect a GitHub token with 'Administration: Read' permission (fine-grained PAT) or 'repo' scope (classic PAT) in Workspace Settings.",
        }

    if classic.get("status") == "forbidden" or rules.get("status") == "forbidden":
        hint = (
            f"GitHub's branch list marks '{default_branch}' as protected, but "
            if branch_flag is True
            else ""
        )
        return {
            "id": "branch-protection",
            "title": "Default branch protection",
            "status": "unknown",
            "status_label": STATUS_LABELS["unknown"],
            "why_it_matters": why,
            "metric_summary": (
                f"Missing permission ('Administration: Read'): {hint}GitHub returned 403 when reading classic branch protection rules on '{default_branch}'."
            ),
            "evidence": (
                [
                    {
                        "label": f"Branch '{default_branch}' protection rules inaccessible (HTTP 403)",
                        "detail": "Requires Repository permission 'Administration: Read' on fine-grained PAT (or 'repo' scope on classic PAT).",
                        "date": None,
                        "url": settings_url,
                    }
                ]
            ),
            "suggested_fix": "Open GitHub Settings → Developer settings → Personal access tokens, enable Repository permissions → Administration: Read-only, then reconnect the updated token in Workspace Settings.",
        }

    if classic.get("status") == "error" or rules.get("status") == "error":
        return {
            "id": "branch-protection",
            "title": "Default branch protection",
            "status": "unknown",
            "status_label": STATUS_LABELS["unknown"],
            "why_it_matters": why,
            "metric_summary": "GitHub returned an error while checking branch protection and rulesets.",
            "evidence": [],
            "suggested_fix": "Verify GitHub connection and permissions in Workspace Settings.",
        }

    has_classic = classic.get("status") == "protected"
    ruleset_items = rules.get("rules") or []
    has_rulesets = len(ruleset_items) > 0

    if not has_classic and not has_rulesets:
        return {
            "id": "branch-protection",
            "title": "Default branch protection",
            "status": "needs_attention",
            "status_label": STATUS_LABELS["needs_attention"],
            "why_it_matters": why,
            "metric_summary": f"No classic branch protection rules or active rulesets found on '{default_branch}'.",
            "evidence": (
                [
                    {
                        "label": f"'{default_branch}' is unprotected",
                        "detail": "0 classic protection rules and 0 branch rulesets configured.",
                        "date": None,
                        "url": settings_url,
                    }
                ]
                if settings_url
                else []
            ),
            "suggested_fix": fix,
        }

    evidence: list[dict[str, Any]] = []
    if has_classic:
        pdata = classic.get("data") or {}
        pr_req = pdata.get("required_pull_request_reviews")
        checks_req = pdata.get("required_status_checks")
        details: list[str] = []
        if pr_req:
            approvals = pr_req.get("required_approving_review_count", 0)
            details.append(f"{pluralize(approvals, 'required approval')}")
        if checks_req:
            details.append("required status checks enabled")
        evidence.append(
            {
                "label": f"Classic branch protection enabled on '{default_branch}'",
                "detail": ", ".join(details) if details else "Classic protection rule active",
                "date": None,
                "url": settings_url,
            }
        )
    if has_rulesets:
        rule_types = sorted({str(r.get("type", "rule")) for r in ruleset_items})
        evidence.append(
            {
                "label": f"{pluralize(len(ruleset_items), 'active ruleset rule')} on '{default_branch}'",
                "detail": f"Rule types: {', '.join(rule_types)}",
                "date": None,
                "url": f"https://github.com/{github_repo}/settings/rules" if github_repo else settings_url,
            }
        )

    parts = []
    if has_classic:
        parts.append("classic protection")
    if has_rulesets:
        parts.append(pluralize(len(ruleset_items), "active ruleset rule"))

    return {
        "id": "branch-protection",
        "title": "Default branch protection",
        "status": "good",
        "status_label": STATUS_LABELS["good"],
        "why_it_matters": why,
        "metric_summary": f"Protected on '{default_branch}' via {' and '.join(parts)}.",
        "evidence": evidence,
        "suggested_fix": "Review rules periodically to ensure required checks stay up to date.",
    }


def _check_vague_commits(
    *,
    github_repo: str | None,
    commits: list[Any],
) -> dict[str, Any]:
    repo_url_base = f"https://github.com/{github_repo}" if github_repo else None
    why = "Unclear messages like 'New changes' or 'Working' make future debugging and onboarding much harder."
    fix = "Use short descriptive commit messages that explain what changed and why."

    if not commits:
        return {
            "id": "vague-commits",
            "title": "Vague commit messages",
            "status": "unknown",
            "status_label": STATUS_LABELS["unknown"],
            "why_it_matters": why,
            "metric_summary": "No commits synced yet.",
            "evidence": [],
            "suggested_fix": "Sync repository commits to inspect commit message clarity.",
        }

    vague_commits = [c for c in commits if is_vague_message(c.message)]
    total = len(commits)
    vague_count = len(vague_commits)
    period_label = _format_date_range([_ensure_utc(c.committed_at) for c in commits])

    if vague_count == 0:
        return {
            "id": "vague-commits",
            "title": "Vague commit messages",
            "status": "good",
            "status_label": STATUS_LABELS["good"],
            "why_it_matters": why,
            "metric_summary": f"0 of {pluralize(total, 'commit')} had vague messages ({period_label}).",
            "evidence": [],
            "suggested_fix": "Keep writing clear commit titles that summarize each change.",
        }

    pct = round((vague_count / total) * 100)
    evidence = [
        {
            "label": (c.message or "(empty message)").splitlines()[0][:90],
            "detail": f"Commit {c.sha[:7]}",
            "date": _ensure_utc(c.committed_at).date().isoformat(),
            "url": f"{repo_url_base}/commit/{c.sha}" if repo_url_base else None,
        }
        for c in vague_commits
    ]

    return {
        "id": "vague-commits",
        "title": "Vague commit messages",
        "status": "needs_attention",
        "status_label": STATUS_LABELS["needs_attention"],
        "why_it_matters": why,
        "metric_summary": (
            f"{pluralize(vague_count, 'commit')} of {total} ({pct}%) used vague messages ({period_label})."
        ),
        "evidence": evidence,
        "suggested_fix": fix,
    }


def build_github_health(
    *,
    project_id: str,
    project_name: str,
    github_repo: str | None,
    default_branch: str | None,
    commits: list[Any],
    prs: list[Any],
    live_github: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """
    Assemble the View 4 (GitHub Health) response with 5 checks sorted so
    'needs_attention' comes first, then 'unknown', then 'good'.
    """
    ref_now = _ensure_utc(now or datetime.now(timezone.utc))
    live = live_github or {}
    unique_commits = _dedup_commits(commits)
    resolved_default_branch = live.get("default_branch") or default_branch

    cards = [
        _check_direct_pushes(
            github_repo=github_repo,
            default_branch=resolved_default_branch,
            commits=unique_commits,
            prs=prs,
            live_github=live,
        ),
        _check_unreviewed_prs(
            github_repo=github_repo,
            default_branch=resolved_default_branch,
            prs=prs,
            live_github=live,
        ),
        _check_stale_branches(
            github_repo=github_repo,
            default_branch=resolved_default_branch,
            live_github=live,
            now=ref_now,
        ),
        _check_branch_protection(
            github_repo=github_repo,
            default_branch=resolved_default_branch,
            live_github=live,
        ),
        _check_vague_commits(
            github_repo=github_repo,
            commits=unique_commits,
        ),
    ]

    # Sort cards: Needs attention first, then Unknown, then Good
    original_index = {c["id"]: idx for idx, c in enumerate(cards)}
    cards.sort(key=lambda c: (STATUS_ORDER[c["status"]], original_index[c["id"]]))

    counts = {
        "needs_attention": sum(1 for c in cards if c["status"] == "needs_attention"),
        "unknown": sum(1 for c in cards if c["status"] == "unknown"),
        "good": sum(1 for c in cards if c["status"] == "good"),
    }

    parts: list[str] = []
    if counts["needs_attention"] > 0:
        parts.append(
            f"{pluralize(counts['needs_attention'], 'check')} need attention"
            if counts["needs_attention"] != 1
            else "1 check needs attention"
        )
    if counts["unknown"] > 0:
        parts.append(
            f"{pluralize(counts['unknown'], 'check')} could not be verified (Unknown)"
            if counts["unknown"] != 1
            else "1 check could not be verified (Unknown)"
        )
    if counts["good"] > 0:
        parts.append(
            f"{pluralize(counts['good'], 'check')} look good"
            if counts["good"] != 1
            else "1 check looks good"
        )

    summary = (
        f"Across {project_name}: " + ", ".join(parts) + "."
        if parts
        else f"GitHub health checks for {project_name}."
    )

    missing_items: list[str] = list(live.get("missing_notes") or [])
    for card in cards:
        if card["status"] == "unknown" and card["suggested_fix"] not in missing_items:
            if card["id"] == "branch-protection":
                missing_items.append(card["metric_summary"])

    return {
        "project_id": project_id,
        "project_name": project_name,
        "github_repo": github_repo,
        "default_branch": resolved_default_branch,
        "summary": summary,
        "counts": counts,
        "missing_notes": missing_items,
        "cards": cards,
    }
