"""
Pure repository analytics helpers for Project Intelligence views.
Calculates all numbers strictly from real repository records; never invents data
and never ranks people by commit count.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

NOREPLY_GITHUB_RE = re.compile(
    r"^(?:\d+\+)?([a-z0-9](?:[a-z0-9-]*[a-z0-9])?)@users\.noreply\.github\.com$",
    re.IGNORECASE,
)
TOKEN_SPLIT_RE = re.compile(r"[^a-z0-9]+")

WEEKLY_TO_MONTHLY_THRESHOLD_WEEKS = 16
INACTIVE_GAP_DAYS_THRESHOLD = 21
ACTIVE_WINDOW_DAYS = 30


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def pluralize(count: int, singular: str, plural: str | None = None) -> str:
    word = singular if count == 1 else (plural or f"{singular}s")
    return f"{count} {word}"


def extract_github_noreply_login(email: str | None) -> str | None:
    if not email:
        return None
    match = NOREPLY_GITHUB_RE.match(email.strip())
    return match.group(1).lower() if match else None


def _month_start(dt: datetime) -> datetime:
    return dt.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _next_month(dt: datetime) -> datetime:
    if dt.month == 12:
        return dt.replace(year=dt.year + 1, month=1, day=1)
    return dt.replace(month=dt.month + 1, day=1)


def _week_start(dt: datetime) -> datetime:
    monday = dt - timedelta(days=dt.weekday())
    return monday.replace(hour=0, minute=0, second=0, microsecond=0)


def build_commit_timeline(
    commits: list[Any],
    now: datetime | None = None,
) -> dict[str, Any]:
    """
    Build a continuous commit timeline from real commit timestamps.
    - Includes zero-commit weeks/months between the earliest commit and now (or latest commit).
    - Always includes the year in bucket labels and handles Dec -> Jan boundaries cleanly.
    - Switches to monthly bars when the total span exceeds 16 weeks.
    """
    if not commits:
        return {"granularity": "week", "buckets": [], "total_weeks": 0}

    ref_now = _ensure_utc(now or datetime.now(timezone.utc))
    commit_dts = [_ensure_utc(c.committed_at) for c in commits]
    earliest = min(commit_dts)
    latest = max(max(commit_dts), ref_now)

    start_week = _week_start(earliest)
    end_week = _week_start(latest)
    total_weeks = ((end_week - start_week).days // 7) + 1

    if total_weeks > WEEKLY_TO_MONTHLY_THRESHOLD_WEEKS:
        counts: dict[datetime, int] = defaultdict(int)
        for dt in commit_dts:
            counts[_month_start(dt)] += 1

        buckets = []
        cursor = _month_start(earliest)
        end_month = _month_start(latest)
        while cursor <= end_month:
            buckets.append(
                {
                    "period_start": cursor.date().isoformat(),
                    "label": cursor.strftime("%b %Y"),
                    "full_label": cursor.strftime("%B %Y"),
                    "year": cursor.year,
                    "commits": counts.get(cursor, 0),
                }
            )
            cursor = _next_month(cursor)

        return {
            "granularity": "month",
            "buckets": buckets,
            "total_weeks": total_weeks,
        }

    counts = defaultdict(int)
    for dt in commit_dts:
        counts[_week_start(dt)] += 1

    buckets = []
    cursor = start_week
    while cursor <= end_week:
        buckets.append(
            {
                "period_start": cursor.date().isoformat(),
                "label": cursor.strftime("%b %d, %Y"),
                "full_label": f"Week of {cursor.strftime('%b %d, %Y')}",
                "year": cursor.year,
                "commits": counts.get(cursor, 0),
            }
        )
        cursor += timedelta(days=7)

    return {
        "granularity": "week",
        "buckets": buckets,
        "total_weeks": total_weeks,
    }


def _name_tokens(text: str) -> set[str]:
    tokens = set()
    for part in TOKEN_SPLIT_RE.split(text.lower()):
        if len(part) >= 4 and not part.isdigit():
            tokens.add(part)
    return tokens


def _compact_alnum(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _canonical_pair(key_a: str, key_b: str) -> tuple[str, str]:
    return (key_a, key_b) if key_a <= key_b else (key_b, key_a)


def resolve_contributor_identities(
    commits: list[Any],
    prs: list[Any],
    matches: list[Any] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """
    Merge duplicate contributor identities automatically using GitHub logins,
    noreply emails, exact emails, and user-confirmed merges.
    Surface uncertain matches (e.g., 'Krishnaraj Singh' vs 'Krishnaraj-06')
    for confirmation, and return active (last 30d) + all-time contributors
    without ranking by commit count.
    """
    ref_now = _ensure_utc(now or datetime.now(timezone.utc))
    cutoff_30d = ref_now - timedelta(days=ACTIVE_WINDOW_DAYS)

    # 1. Collect raw identity records from commits & PRs
    raw_records: list[dict[str, Any]] = []
    for c in commits:
        name = (getattr(c, "author_name", None) or "Unknown").strip()
        email = (getattr(c, "author_email", None) or "").strip().lower()
        explicit_login = (getattr(c, "author_login", None) or "").strip().lower() or None
        noreply_login = extract_github_noreply_login(email)
        login = explicit_login or noreply_login
        dt = _ensure_utc(c.committed_at)

        if login:
            identity_key = f"login:{login}"
        elif email:
            identity_key = f"email:{email}"
        else:
            identity_key = f"name:{name.lower()}"

        raw_records.append(
            {
                "key": identity_key,
                "name": name,
                "email": email or None,
                "login": login,
                "dt": dt,
                "from_pr": False,
            }
        )

    for pr in prs:
        author = (getattr(pr, "author", None) or "").strip()
        if not author:
            continue
        login = author.lower()
        dt = _ensure_utc(pr.merged_at or pr.updated_at or pr.created_at)
        raw_records.append(
            {
                "key": f"login:{login}",
                "name": author,
                "email": None,
                "login": login,
                "dt": dt,
                "from_pr": True,
            }
        )

    if not raw_records:
        return {
            "active_contributors_30d": [],
            "all_contributors": [],
            "all_time_count": 0,
            "merged_count": 0,
            "uncertain_matches": [],
            "resolved_matches": [],
        }

    # Track a human-readable label per raw identity key before merging
    names_by_raw_key: dict[str, set[str]] = {}
    for rec in raw_records:
        names_by_raw_key.setdefault(rec["key"], set()).add(rec["name"])

    def _raw_label(raw_key: str) -> str:
        candidates = names_by_raw_key.get(raw_key)
        if candidates:
            return sorted(
                candidates,
                key=lambda n: (0 if " " in n else 1, -len(n), n.lower()),
            )[0]
        return raw_key.split(":", 1)[-1]

    # 2. Union-Find to merge by exact login, exact email, and confirmed manual pairs
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            # Prefer login: key as canonical representative when available
            if rb.startswith("login:") and not ra.startswith("login:"):
                parent[ra] = rb
            else:
                parent[rb] = ra

    by_login: dict[str, str] = {}
    by_email: dict[str, str] = {}
    for rec in raw_records:
        k = rec["key"]
        find(k)
        if rec["login"]:
            if rec["login"] in by_login:
                union(k, by_login[rec["login"]])
            else:
                by_login[rec["login"]] = k
        if rec["email"]:
            if rec["email"] in by_email:
                union(k, by_email[rec["email"]])
            else:
                by_email[rec["email"]] = k

    confirmed_pairs: set[tuple[str, str]] = set()
    dismissed_pairs: set[tuple[str, str]] = set()
    resolved_matches: list[dict[str, Any]] = []
    for m in matches or []:
        pair = _canonical_pair(m.source_key, m.target_key)
        if m.status in ("confirmed", "dismissed"):
            resolved_matches.append(
                {
                    "source_key": pair[0],
                    "target_key": pair[1],
                    "primary_name": _raw_label(pair[0]),
                    "secondary_name": _raw_label(pair[1]),
                    "status": m.status,
                }
            )
        if m.status == "confirmed":
            confirmed_pairs.add(pair)
            if pair[0] in parent and pair[1] in parent:
                union(pair[0], pair[1])
        elif m.status == "dismissed":
            dismissed_pairs.add(pair)

    # 3. Aggregate merged contributor clusters
    clusters: dict[str, dict[str, Any]] = {}
    for rec in raw_records:
        root = find(rec["key"])
        cluster = clusters.setdefault(
            root,
            {
                "canonical_key": root,
                "names": set(),
                "logins": set(),
                "emails": set(),
                "raw_keys": set(),
                "last_active_at": rec["dt"],
            },
        )
        cluster["names"].add(rec["name"])
        cluster["raw_keys"].add(rec["key"])
        if rec["login"]:
            cluster["logins"].add(rec["login"])
        if rec["email"]:
            cluster["emails"].add(rec["email"])
        if rec["dt"] > cluster["last_active_at"]:
            cluster["last_active_at"] = rec["dt"]

    resolved: list[dict[str, Any]] = []
    for root, cluster in clusters.items():
        names_sorted = sorted(
            cluster["names"],
            key=lambda n: (
                0 if " " in n else 1,
                0 if n.lower() not in cluster["logins"] else 1,
                -len(n),
                n.lower(),
            ),
        )
        display_name = names_sorted[0]
        logins = sorted(cluster["logins"])
        primary_login = logins[0] if logins else None
        merged_from_multiple = len(cluster["names"]) > 1 or len(cluster["raw_keys"]) > 1
        last_dt = cluster["last_active_at"]

        resolved.append(
            {
                "id": root,
                "name": display_name,
                "github_login": primary_login,
                "aliases": sorted(n for n in cluster["names"] if n != display_name),
                "merged": merged_from_multiple,
                "last_active_at": last_dt.isoformat(),
                "active_last_30d": last_dt >= cutoff_30d,
                "_raw_keys": cluster["raw_keys"],
                "_tokens": _name_tokens(" ".join([*cluster["names"], *logins])),
                "_compact": " ".join(_compact_alnum(v) for v in [*cluster["names"], *logins]),
            }
        )

    # Alphabetical order (NEVER ranked by commit count)
    resolved.sort(key=lambda item: item["name"].casefold())

    # 4. Detect uncertain matches among remaining distinct clusters
    uncertain_matches: list[dict[str, Any]] = []
    for i in range(len(resolved)):
        for j in range(i + 1, len(resolved)):
            a, b = resolved[i], resolved[j]
            pair_key = _canonical_pair(a["id"], b["id"])
            if pair_key in confirmed_pairs or pair_key in dismissed_pairs:
                continue
            # Also check if any raw key pair was dismissed
            if any(
                _canonical_pair(ka, kb) in dismissed_pairs
                for ka in a["_raw_keys"]
                for kb in b["_raw_keys"]
            ):
                continue

            shared_tokens = sorted(a["_tokens"] & b["_tokens"])
            matched_token = shared_tokens[0] if shared_tokens else None
            if not matched_token:
                # Check long token (>= 6 chars) inside concatenated usernames like "singhkrishnaraj"
                long_a = sorted((t for t in a["_tokens"] if len(t) >= 6), key=len, reverse=True)
                long_b = sorted((t for t in b["_tokens"] if len(t) >= 6), key=len, reverse=True)
                for tok in long_a:
                    if tok in b["_compact"]:
                        matched_token = tok
                        break
                if not matched_token:
                    for tok in long_b:
                        if tok in a["_compact"]:
                            matched_token = tok
                            break

            if matched_token:
                uncertain_matches.append(
                    {
                        "source_key": pair_key[0],
                        "target_key": pair_key[1],
                        "primary_name": a["name"],
                        "primary_login": a["github_login"],
                        "secondary_name": b["name"],
                        "secondary_login": b["github_login"],
                        "reason": (
                            f'Both share "{matched_token}", without a shared GitHub login or email on older records.'
                        ),
                    }
                )

    public_contributors = [
        {
            "id": item["id"],
            "name": item["name"],
            "github_login": item["github_login"],
            "aliases": item["aliases"],
            "merged": item["merged"],
            "last_active_at": item["last_active_at"],
            "active_last_30d": item["active_last_30d"],
        }
        for item in resolved
    ]

    active_30d = [c for c in public_contributors if c["active_last_30d"]]
    merged_count = sum(1 for c in public_contributors if c["merged"])

    return {
        "active_contributors_30d": active_30d,
        "all_contributors": public_contributors,
        "all_time_count": len(public_contributors),
        "merged_count": merged_count,
        "uncertain_matches": uncertain_matches,
        "resolved_matches": resolved_matches,
    }


def _longest_internal_gap(dates: list[datetime]) -> tuple[int, datetime, datetime] | None:
    if len(dates) < 2:
        return None
    sorted_dts = sorted(dates)
    best: tuple[int, datetime, datetime] | None = None
    for prev_dt, next_dt in zip(sorted_dts, sorted_dts[1:]):
        gap_days = (next_dt - prev_dt).days
        if gap_days >= INACTIVE_GAP_DAYS_THRESHOLD:
            if best is None or gap_days > best[0]:
                best = (gap_days, prev_dt, next_dt)
    return best


def build_overview_summary(
    project_name: str,
    commits: list[Any],
    prs: list[Any],
    issues: list[Any],
    active_30d_count: int,
    all_time_contributors_count: int,
    last_activity_at: datetime | None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """
    Generate a plain-English summary leading with recent 30-day activity compared
    against earlier periods, explicitly calling out any long inactive gap.
    """
    ref_now = _ensure_utc(now or datetime.now(timezone.utc))
    cutoff_30d = ref_now - timedelta(days=30)
    cutoff_60d = ref_now - timedelta(days=60)

    total_commits = len(commits)
    open_prs = sum(1 for pr in prs if pr.state == "open")
    merged_prs = sum(1 for pr in prs if pr.state == "merged")
    total_issues = len(issues)

    if total_commits == 0 and len(prs) == 0 and total_issues == 0:
        return {
            "summary": (
                f"No repository activity has been synced for {project_name} yet. "
                "Link a repository and run Sync on the Projects page to populate this overview."
            ),
            "recent_commits_30d": 0,
            "previous_commits_30d": 0,
            "days_since_last_activity": None,
        }

    commit_dts = [_ensure_utc(c.committed_at) for c in commits]
    recent_commits_30d = sum(1 for dt in commit_dts if dt >= cutoff_30d)
    previous_commits_30d = sum(1 for dt in commit_dts if cutoff_60d <= dt < cutoff_30d)
    earlier_commits = total_commits - recent_commits_30d

    recent_prs_30d = sum(
        1
        for pr in prs
        if _ensure_utc(pr.merged_at or pr.updated_at or pr.created_at) >= cutoff_30d
    )

    days_since_last = (
        max(0, (ref_now - _ensure_utc(last_activity_at)).days)
        if last_activity_at
        else None
    )

    all_activity_dates = [
        *commit_dts,
        *(_ensure_utc(pr.merged_at or pr.updated_at or pr.created_at) for pr in prs),
    ]
    longest_gap = _longest_internal_gap(all_activity_dates)

    sentences: list[str] = []

    if recent_commits_30d > 0 or recent_prs_30d > 0:
        if previous_commits_30d > 0:
            if recent_commits_30d > previous_commits_30d:
                comparison = f"up from {pluralize(previous_commits_30d, 'commit')} in the prior 30 days"
            elif recent_commits_30d < previous_commits_30d:
                comparison = f"down from {pluralize(previous_commits_30d, 'commit')} in the prior 30 days"
            else:
                comparison = f"matching {pluralize(previous_commits_30d, 'commit')} in the prior 30 days"
        elif earlier_commits > 0:
            comparison = f"after {pluralize(earlier_commits, 'earlier commit')} prior to that"
        else:
            comparison = "its first recorded activity"

        sentences.append(
            f"In the last 30 days, {project_name} recorded {pluralize(recent_commits_30d, 'commit')} "
            f"({comparison}) across {pluralize(active_30d_count, 'active contributor')}."
        )
    else:
        if days_since_last is not None:
            gap_desc = (
                f"{pluralize(days_since_last, 'day')}"
                if days_since_last < 14
                else f"{pluralize(days_since_last, 'day')} ({pluralize(days_since_last // 7, 'week')})"
            )
            sentences.append(
                f"No activity in the last {gap_desc} for {project_name}."
            )
        else:
            sentences.append(f"No activity in the last 30 days for {project_name}.")

        if total_commits > 0:
            sentences.append(
                f"Earlier periods recorded {pluralize(total_commits, 'commit')} across "
                f"{pluralize(all_time_contributors_count, 'contributor')}."
            )

    if longest_gap and (days_since_last is None or longest_gap[0] > days_since_last):
        gap_days, gap_start, gap_end = longest_gap
        sentences.append(
            f"Earlier history also had a {pluralize(gap_days, 'day')} quiet gap between "
            f"{gap_start.strftime('%b %d, %Y')} and {gap_end.strftime('%b %d, %Y')}."
        )

    pr_parts = []
    if open_prs > 0:
        pr_parts.append(f"{open_prs} open")
    if merged_prs > 0:
        pr_parts.append(f"{merged_prs} merged")
    if pr_parts:
        sentences.append(
            f"Pull requests: {', '.join(pr_parts)}."
        )
    elif total_issues > 0:
        sentences.append(f"{pluralize(total_issues, 'issue')} tracked.")

    return {
        "summary": " ".join(sentences),
        "recent_commits_30d": recent_commits_30d,
        "previous_commits_30d": previous_commits_30d,
        "days_since_last_activity": days_since_last,
    }
