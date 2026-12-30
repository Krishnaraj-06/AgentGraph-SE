"""
Evidence-based project Timeline analytics for View 2.

Rules enforced here:
- Groups commits using linked PRs/issues, clean changed files, and non-vague commit messages.
- Vague commit messages (e.g. "New changes", "Changes", "Working", "Bit better") are never
  guessed from message text alone; commits without confident evidence go to "Other".
- Never marks any feature "completed" unless supported by merged PR / closed issue evidence.
- Supports persisted AI-refined theme labels & summaries grounded solely in real commit/PR/issue data.
- Splits busy months (>= 15 unique commits) into weekly sub-periods (newest first) and marks
  inactive gaps (>= 21 days) explicitly.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from app.graph.insights import (
    INACTIVE_GAP_DAYS_THRESHOLD,
    _ensure_utc,
    pluralize,
    resolve_contributor_identities,
)

BUSY_MONTH_COMMIT_THRESHOLD = 15

PR_NUMBER_RE = re.compile(
    r"(?:merge pull request #(\d+)|\(#(\d+)\)|\bpr\s*#?(\d+)\b)",
    re.IGNORECASE,
)
MERGE_BRANCH_RE = re.compile(r"^merge branch ['\"]([^'\"]+)['\"]", re.IGNORECASE)
ISSUE_REF_RE = re.compile(r"(?:^|[\s(])#(\d+)\b")
JIRA_KEY_RE = re.compile(r"\b([A-Z]{2,10}-\d+)\b")
NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")

NOISE_PREFIXES = (
    "node_modules/",
    ".vite/",
    ".local/",
    "attached_assets/",
    "downloads/",
    "__pycache__/",
    ".pytest_cache/",
    ".next/",
    "dist/",
    "build/",
    ".vscode/",
)
NOISE_FILENAMES = {
    ".gitkeep",
    ".replit",
    "replit.md",
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    ".ds_store",
}
NOISE_EXTENSIONS = (
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".ico",
    ".svg",
    ".lock",
    ".db",
    ".sqlite",
    ".sqlite3",
    ".bin",
)

VAGUE_MESSAGE_EXACT = {
    "new changes",
    "changes",
    "change",
    "update",
    "updates",
    "updated",
    "working",
    "running",
    "code",
    "bit better",
    "finale",
    "final",
    "resolved issue",
    "resolve issue",
    "fixed",
    "fix",
    "fix issue",
    "wip",
    "test",
    "tests",
    "aiml",
    "initial commit",
    "first commit",
    "misc",
    "cleanup",
    "temp",
    "done",
    "commit",
    "minor fix",
    "bug fix",
    "bugfix",
    "saved your changes before starting work",
}

VAGUE_MESSAGE_PATTERNS = (
    re.compile(r"^(?:update|reset)\s+agent\s+state\b", re.IGNORECASE),
    re.compile(r"^track\s+progress\s+on\s+migrating\s+replit\s+agent\b", re.IGNORECASE),
    re.compile(r"^(?:set\s+up|update)\s+(?:the\s+)?project\s+to\s+run\s+in\s+(?:the\s+)?replit\b", re.IGNORECASE),
    re.compile(r"^update\s+project\s+description\b", re.IGNORECASE),
    re.compile(r"^report\s+directory$", re.IGNORECASE),
    re.compile(r"^functional\s+working\s+on\s+port$", re.IGNORECASE),
    re.compile(r"^file\s+ready$", re.IGNORECASE),
)


@dataclass(frozen=True)
class ThemeRule:
    theme_id: str
    label: str
    file_patterns: tuple[str, ...]
    text_patterns: tuple[str, ...]


THEME_RULES: tuple[ThemeRule, ...] = (
    ThemeRule(
        theme_id="face-verification",
        label="Face verification",
        file_patterns=(
            "face-verification",
            "face-registration",
            "face_landmark",
            "face_recognition",
            "tiny_face_detector",
            "check-alice-face",
            "clear-faces",
            "clear-all-faces",
            "face_match",
            "face-match",
        ),
        text_patterns=(
            "face verification",
            "face matching",
            "face recognition",
            "face model",
            "face registration",
            "biometric",
            "face-verification",
        ),
    ),
    ThemeRule(
        theme_id="qr-checkin",
        label="QR attendance & check-in",
        file_patterns=(
            "checkin.html",
            "student-checkin",
            "qr-fix",
            "qrcode",
            "qr_code",
            "geofenc",
        ),
        text_patterns=(
            "qr code",
            "qr-code",
            "qr scanner",
            "barcode scanner",
            "attendance scanner",
            "check-in",
            "checkin",
            "geofenc",
            "two-minute timer",
            "2-minute timer",
            "attendance tracking",
            "live attendance",
            "classroom information",
        ),
    ),
    ThemeRule(
        theme_id="faculty-dashboard-exports",
        label="Faculty dashboard & exports",
        file_patterns=(
            "faculty-dashboard",
            "analytics-demo",
            "fix-excel-export",
            "xlsx",
            "json2csv",
        ),
        text_patterns=(
            "faculty dashboard",
            "teacher dashboard",
            "csv export",
            "excel export",
            "export functionality",
            "faculty analytics",
            "attendance analytics",
        ),
    ),
    ThemeRule(
        theme_id="student-portal",
        label="Student portal & profile uploads",
        file_patterns=(
            "student-dashboard",
            "student-portal",
            "profile-photo",
        ),
        text_patterns=(
            "student dashboard",
            "profile photo",
            "photo upload",
            "student portal",
        ),
    ),
    ThemeRule(
        theme_id="ai-leave-analyzer",
        label="AI leave analyzer",
        file_patterns=(
            "ai-leave-analyzer",
            "ai-leave-frontend",
            "ai-leave-styles",
            "leave-analyzer",
        ),
        text_patterns=(
            "leave analyzer",
            "ai leave",
            "ai powered system",
        ),
    ),
    ThemeRule(
        theme_id="auth-security",
        label="Authentication & security",
        file_patterns=(
            "login.html",
            "token-manager",
            "core/security.py",
            "endpoints/auth.py",
            "auth.py",
            "auth.ts",
            "auth-store",
        ),
        text_patterns=(
            "authentication",
            "login",
            "jwt",
            "oauth",
            "cors",
            "multer",
            "harden security",
            "security hygiene",
            "default users",
            "session expiration",
            "token",
        ),
    ),
    ThemeRule(
        theme_id="knowledge-graph",
        label="Knowledge graph & insights",
        file_patterns=(
            "backend/app/graph/",
            "app/graph/",
            "[workspace]/graph/",
            "graph-api.ts",
            "db/neo4j.py",
        ),
        text_patterns=(
            "knowledge graph",
            "neo4j",
            "graph visualization",
            "graph build",
            "project intelligence",
            "overview view",
        ),
    ),
    ThemeRule(
        theme_id="ai-copilot",
        label="AI copilot & agents",
        file_patterns=(
            "backend/app/agents/",
            "app/agents/",
            "copilot",
            "qdrant.py",
            "core/llm.py",
        ),
        text_patterns=(
            "copilot",
            "orchestrator",
            "multi-agent",
            "qdrant",
            "rag",
        ),
    ),
    ThemeRule(
        theme_id="integrations-sync",
        label="GitHub & Jira sync",
        file_patterns=(
            "app/ingestion/",
            "endpoints/github.py",
            "endpoints/jira.py",
        ),
        text_patterns=(
            "github ingestion",
            "jira ingestion",
            "data ingestion",
            "github sync",
            "jira sync",
            "re-sync",
        ),
    ),
    ThemeRule(
        theme_id="backend-refactor",
        label="Backend structure & tests",
        file_patterns=(
            "backend/tests/",
            "tests/",
            "pyproject.toml",
            "spatial",
        ),
        text_patterns=(
            "modularize backend",
            "integration tests",
            "pytest",
            "unit tests",
            "spatial_distance",
            "refactor",
        ),
    ),
    ThemeRule(
        theme_id="deployment-ci",
        label="Deployment & CI/CD",
        file_patterns=(
            "dockerfile",
            "docker-compose",
            "render.yaml",
            "railway.json",
            "netlify.toml",
            "procfile",
            ".github/workflows/",
            "deployment_guide.md",
            "generate-ssl",
            "convert-cert",
        ),
        text_patterns=(
            "dockerfile",
            "render deployment",
            "railway",
            "heroku",
            "ci/cd",
            "github actions",
            "deployment",
            "ssl",
        ),
    ),
    ThemeRule(
        theme_id="dependencies",
        label="Dependencies & configuration",
        file_patterns=(
            "package.json",
            "requirements.txt",
            "pyproject.toml",
        ),
        text_patterns=(
            "dependencies",
            "dependency",
            "environment variable",
        ),
    ),
    ThemeRule(
        theme_id="documentation",
        label="Documentation & local setup",
        file_patterns=(
            "readme.md",
            "readme_local_setup.md",
            "setup.md",
            "local_setup.md",
            "local_development_guide.md",
            "todo.md",
            ".env.example",
            "license",
        ),
        text_patterns=(
            "readme",
            "architecture",
            "setup guide",
            "local setup",
            "documentation",
            "project scaffold",
        ),
    ),
)

DOMAIN_STOPWORDS = {
    "app",
    "src",
    "backend",
    "frontend",
    "components",
    "lib",
    "utils",
    "api",
    "v1",
    "endpoints",
    "models",
    "schemas",
    "core",
    "db",
    "js",
    "css",
    "html",
    "ts",
    "tsx",
    "py",
    "md",
    "json",
    "yaml",
    "yml",
    "index",
    "main",
    "page",
    "server",
    "config",
    "package",
    "attendiq",
    "faculty",
    "student",
    "modern",
    "dashboard",
    "replit",
}


def _compile_text_pattern(pat: str) -> re.Pattern[str]:
    escaped = re.escape(pat)
    prefix = r"\b" if pat[0].isalnum() else ""
    suffix = r"\b" if pat[-1].isalnum() else ""
    return re.compile(f"{prefix}{escaped}{suffix}")


_COMPILED_THEME_TEXT_RES: dict[str, tuple[re.Pattern[str], ...]] = {
    rule.theme_id: tuple(_compile_text_pattern(pat) for pat in rule.text_patterns)
    for rule in THEME_RULES
}


def parse_changed_files(raw: str | None) -> tuple[list[str], bool]:
    """Return (file_list, files_fetched_bool)."""
    if raw is None:
        return [], False
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [str(item) for item in parsed if item], True
    except Exception:
        pass
    return [], True


def split_clean_and_noise_files(files: list[str]) -> tuple[list[str], list[str]]:
    clean: list[str] = []
    noise: list[str] = []
    for f in files:
        lower = f.strip().lower()
        basename = lower.rsplit("/", 1)[-1]
        if (
            lower.startswith(NOISE_PREFIXES)
            or basename in NOISE_FILENAMES
            or lower.endswith(NOISE_EXTENSIONS)
        ):
            noise.append(f)
        else:
            clean.append(f)
    return clean, noise


def is_vague_message(message: str | None) -> bool:
    if not message:
        return True
    first_line = message.strip().splitlines()[0].strip()
    if not first_line:
        return True
    for pat in VAGUE_MESSAGE_PATTERNS:
        if pat.search(first_line):
            return True
    normalized = NON_ALNUM_RE.sub(" ", first_line.lower()).strip()
    if not normalized or normalized in VAGUE_MESSAGE_EXACT:
        return True
    tokens = normalized.split()
    if len(tokens) == 1 and len(tokens[0]) <= 8:
        return True
    return False


def _match_text_patterns(
    text: str,
    patterns: tuple[str, ...],
    *,
    compiled_res: tuple[re.Pattern[str], ...] | None = None,
) -> int:
    lower = text.lower()
    if compiled_res is not None:
        return sum(1 for rx in compiled_res if rx.search(lower))
    hits = 0
    for pat in patterns:
        escaped = re.escape(pat)
        prefix = r"\b" if pat[0].isalnum() else ""
        suffix = r"\b" if pat[-1].isalnum() else ""
        if re.search(f"{prefix}{escaped}{suffix}", lower):
            hits += 1
    return hits


def _match_file_patterns(clean_files: list[str], patterns: tuple[str, ...]) -> int:
    hits = 0
    for f in clean_files:
        lower = f.lower()
        if any(pat in lower for pat in patterns):
            hits += 1
    return hits


def _build_pr_and_issue_indexes(prs: list[Any], issues: list[Any]) -> dict[str, Any]:
    prs_by_sha: dict[str, list[Any]] = defaultdict(list)
    pr_by_number: dict[int, Any] = {}
    prs_by_head_branch: dict[str, list[Any]] = defaultdict(list)

    for pr in prs:
        pr_by_number[pr.number] = pr
        head_b = (getattr(pr, "head_branch", None) or "").strip().lower()
        if head_b and head_b not in ("main", "master", "develop"):
            prs_by_head_branch[head_b].append(pr)
        pr_shas_raw = getattr(pr, "commit_shas", None)
        if pr_shas_raw:
            try:
                parsed = json.loads(pr_shas_raw)
                if isinstance(parsed, list):
                    for s in parsed:
                        if s:
                            prs_by_sha[str(s)].append(pr)
            except Exception:
                pass

    issues_by_key_norm: dict[str, Any] = {}
    for issue in issues:
        key_norm = (getattr(issue, "issue_key", None) or "").strip()
        if key_norm:
            issues_by_key_norm[key_norm] = issue
            issues_by_key_norm[key_norm.upper()] = issue

    return {
        "prs_by_sha": prs_by_sha,
        "pr_by_number": pr_by_number,
        "prs_by_head_branch": prs_by_head_branch,
        "issues_by_key_norm": issues_by_key_norm,
    }


def _link_commit_to_prs(
    commit: Any,
    prs: list[Any],
    *,
    indexes: dict[str, Any] | None = None,
) -> list[Any]:
    linked: list[Any] = []
    seen_nums: set[int] = set()
    first_line = (commit.message or "").splitlines()[0] if commit.message else ""

    if indexes is not None:
        for pr in indexes["prs_by_sha"].get(commit.sha, ()):
            if pr.number not in seen_nums:
                linked.append(pr)
                seen_nums.add(pr.number)

        for match in PR_NUMBER_RE.finditer(first_line):
            num_str = next((g for g in match.groups() if g), None)
            if not num_str:
                continue
            num = int(num_str)
            if num in seen_nums:
                continue
            pr = indexes["pr_by_number"].get(num)
            if pr is not None:
                linked.append(pr)
                seen_nums.add(num)

        branch_match = MERGE_BRANCH_RE.match(first_line)
        if branch_match:
            branch_name = branch_match.group(1).strip().lower()
            for pr in indexes["prs_by_head_branch"].get(branch_name, ()):
                if pr.number not in seen_nums:
                    linked.append(pr)
                    seen_nums.add(pr.number)
        return linked

    for pr in prs:
        pr_shas_raw = getattr(pr, "commit_shas", None)
        if pr_shas_raw:
            try:
                if commit.sha in json.loads(pr_shas_raw):
                    linked.append(pr)
                    seen_nums.add(pr.number)
                    continue
            except Exception:
                pass

    for match in PR_NUMBER_RE.finditer(first_line):
        num_str = next((g for g in match.groups() if g), None)
        if not num_str:
            continue
        num = int(num_str)
        if num in seen_nums:
            continue
        for pr in prs:
            if pr.number == num:
                linked.append(pr)
                seen_nums.add(num)

    branch_match = MERGE_BRANCH_RE.match(first_line)
    if branch_match:
        branch_name = branch_match.group(1).strip().lower()
        for pr in prs:
            if pr.number not in seen_nums and (pr.head_branch or "").strip().lower() == branch_name:
                if branch_name not in ("main", "master", "develop"):
                    linked.append(pr)
                    seen_nums.add(pr.number)

    return linked


def _link_commit_to_issues(
    commit: Any,
    linked_prs: list[Any],
    issues: list[Any],
    *,
    indexes: dict[str, Any] | None = None,
) -> list[Any]:
    if not issues:
        return []
    text_sources = [commit.message or "", getattr(commit, "branch", "") or ""]
    for pr in linked_prs:
        text_sources.append(pr.title or "")
        text_sources.append(getattr(pr, "body", "") or "")
        text_sources.append(getattr(pr, "head_branch", "") or "")
    combined = "\n".join(text_sources)

    referenced_keys: set[str] = set()
    pr_numbers = {str(pr.number) for pr in linked_prs}
    for m in ISSUE_REF_RE.finditer(combined):
        num = m.group(1)
        if num not in pr_numbers:
            referenced_keys.add(f"#{num}")
    for m in JIRA_KEY_RE.finditer(combined):
        referenced_keys.add(m.group(1).upper())

    if indexes is not None:
        if not referenced_keys:
            return []
        key_map = indexes["issues_by_key_norm"]
        matched: list[Any] = []
        seen_ids: set[int] = set()
        for rkey in referenced_keys:
            iss = key_map.get(rkey) or key_map.get(rkey.upper())
            if iss is not None and id(iss) not in seen_ids:
                seen_ids.add(id(iss))
                matched.append(iss)
        return matched

    matched = []
    for issue in issues:
        key_norm = (issue.issue_key or "").strip()
        if key_norm in referenced_keys or key_norm.upper() in referenced_keys:
            matched.append(issue)
    return matched


def _derive_dynamic_module_theme(clean_files: list[str], linked_prs: list[Any]) -> tuple[str, str] | None:
    """
    For repositories using modules outside THEME_RULES, derive a clean theme from
    focused PR titles/branches or shared non-noise file stems.
    """
    if linked_prs:
        pr = linked_prs[0]
        title = (pr.title or "").strip()
        if title and not is_vague_message(title):
            # Clean conventional prefix like "feat: " or "refactor: "
            cleaned = re.sub(r"^(?:feat|fix|refactor|docs|chore|ci)(?:\([^)]+\))?:\s*", "", title, flags=re.IGNORECASE)
            short = cleaned[:48].rstrip(" .,;:-")
            if len(short) >= 6:
                slug = NON_ALNUM_RE.sub("-", short.lower()).strip("-")[:40]
                return f"pr-{pr.number}-{slug}", short

    if 1 <= len(clean_files) <= 10:
        stems: Counter[str] = Counter()
        for f in clean_files:
            parts = [p.lower() for p in f.split("/") if p]
            for part in parts:
                token = part.split(".")[0]
                if len(token) >= 4 and token not in DOMAIN_STOPWORDS and not token.isdigit():
                    stems[token] += 1
                    break
        if stems:
            top_token, count = stems.most_common(1)[0]
            if count >= max(1, (len(clean_files) + 1) // 2):
                label = top_token.replace("-", " ").replace("_", " ").capitalize()
                return f"module-{top_token}", f"{label} module"
    return None


def classify_commit_theme(
    commit: Any,
    linked_prs: list[Any],
    linked_issues: list[Any],
) -> tuple[str, str, list[str]]:
    """
    Assign a single confident theme to a commit using:
      1) Linked PRs / Issues
      2) Clean (non-noise) changed files
      3) Non-vague commit messages
    Returns (theme_id, theme_label, evidence_reasons).
    Unconfident commits ALWAYS return ("other", "Other", [...]).
    """
    raw_files, files_fetched = parse_changed_files(getattr(commit, "changed_files", None))
    clean_files, noise_files = split_clean_and_noise_files(raw_files)
    first_line = (commit.message or "").splitlines()[0].strip() if commit.message else ""
    vague = is_vague_message(commit.message)

    # Pure noise-only commits without a focused PR/issue belong in Other
    if files_fetched and raw_files and not clean_files and not linked_prs and not linked_issues:
        return "other", "Other", ["Only environment, asset, or dependency lock files changed."]

    # Very broad bulk commits without a focused PR/issue cannot be assigned cleanly
    is_bulk_dump = len(clean_files) >= 25 or (len(raw_files) >= 80 and len(clean_files) >= 12)
    if is_bulk_dump and vague and not linked_prs and not linked_issues:
        return "other", "Other", ["Large multi-area commit with a generic message."]

    pr_issue_text = " ".join(
        [
            *(f"{pr.title} {getattr(pr, 'head_branch', '')}" for pr in linked_prs),
            *(f"{iss.summary}" for iss in linked_issues),
        ]
    )
    msg_text = "" if vague else first_line

    scores: dict[str, float] = defaultdict(float)
    file_scores: dict[str, float] = defaultdict(float)
    reasons: dict[str, list[str]] = defaultdict(list)

    for rule in THEME_RULES:
        compiled = _COMPILED_THEME_TEXT_RES.get(rule.theme_id)
        pr_hits = _match_text_patterns(pr_issue_text, rule.text_patterns, compiled_res=compiled) if pr_issue_text.strip() else 0
        file_hits = _match_file_patterns(clean_files, rule.file_patterns) if clean_files else 0
        msg_hits = _match_text_patterns(msg_text, rule.text_patterns, compiled_res=compiled) if msg_text else 0

        if pr_hits:
            scores[rule.theme_id] += 3.0 * pr_hits
            reasons[rule.theme_id].append("Matched linked PR or issue")
        if file_hits:
            # Normalize file hits so docs don't accidentally win a giant code commit
            ratio = file_hits / max(1, len(clean_files))
            weight = 2.5 if ratio >= 0.4 or file_hits >= 2 else 1.2
            scores[rule.theme_id] += weight
            file_scores[rule.theme_id] += weight
            reasons[rule.theme_id].append(f"Matched {pluralize(file_hits, 'changed file')}")
        if msg_hits:
            scores[rule.theme_id] += 2.0 * msg_hits
            reasons[rule.theme_id].append("Matched commit message")

    # Prevent documentation/dependencies from capturing commits that also target feature code
    for secondary_id in ("documentation", "dependencies"):
        if secondary_id in scores and clean_files and len(scores) > 1:
            sec_rule = next(r for r in THEME_RULES if r.theme_id == secondary_id)
            sec_hits = _match_file_patterns(clean_files, sec_rule.file_patterns)
            if sec_hits < len(clean_files):
                scores[secondary_id] *= 0.4

    if scores:
        ranked = sorted(
            scores.items(),
            key=lambda kv: (-kv[1], -file_scores.get(kv[0], 0.0), kv[0]),
        )
        best_id, best_score = ranked[0]

        has_pr_or_issue = bool(linked_prs or linked_issues)
        if best_score >= 1.8 or (has_pr_or_issue and best_score >= 1.5):
            if not (vague and len(clean_files) > 20 and not has_pr_or_issue):
                rule_map = {r.theme_id: r.label for r in THEME_RULES}
                return best_id, rule_map[best_id], reasons[best_id]

    # Dynamic fallback only when non-vague or backed by a focused PR / focused single-module file set
    if not vague or linked_prs:
        dynamic = _derive_dynamic_module_theme(clean_files, linked_prs)
        if dynamic:
            dyn_id, dyn_label = dynamic
            ev = ["Grouped by linked PR"] if linked_prs else ["Grouped by focused module files"]
            return dyn_id, dyn_label, ev

    note = (
        "Vague commit message with no fetched file details yet."
        if not files_fetched and vague
        else "Could not be matched to a single feature confidently."
    )
    return "other", "Other", [note]


def _month_bounds(dt: datetime) -> tuple[datetime, datetime]:
    start = dt.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if start.month == 12:
        next_m = start.replace(year=start.year + 1, month=1, day=1)
    else:
        next_m = start.replace(month=start.month + 1, day=1)
    return start, next_m - timedelta(seconds=1)


def _split_busy_month_into_weeks(
    month_start: datetime,
    month_end: datetime,
    month_commits: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Split a busy month into weekly buckets clipped to the month, newest week first."""
    buckets: dict[datetime, list[dict[str, Any]]] = defaultdict(list)
    for item in month_commits:
        dt = item["committed_at_dt"]
        monday = (dt - timedelta(days=dt.weekday())).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        clipped_start = max(monday, month_start)
        buckets[clipped_start].append(item)

    periods: list[dict[str, Any]] = []
    for start_dt in sorted(buckets.keys(), reverse=True):
        sunday = start_dt + timedelta(days=(6 - start_dt.weekday()))
        end_dt = min(sunday.replace(hour=23, minute=59, second=59), month_end)
        label = f"Week of {start_dt.strftime('%b %d')} – {end_dt.strftime('%b %d, %Y')}"
        periods.append(
            {
                "id": f"{start_dt.date().isoformat()}",
                "label": label,
                "granularity": "week",
                "start_date": start_dt.date().isoformat(),
                "end_date": end_dt.date().isoformat(),
                "commits": buckets[start_dt],
            }
        )
    return periods


CONVENTIONAL_PREFIX_RE = re.compile(
    r"^(?:feat|fix|refactor|docs|chore|ci|build|perf|style|test|security)(?:\([^)]*\))?!?:\s*",
    re.IGNORECASE,
)
MERGE_COMMIT_TITLE_RE = re.compile(
    r"^merge\s+(?:pull\s+request\s+#\d+.*|branch\s+['\"][^'\"]+['\"].*)$",
    re.IGNORECASE,
)
TRAILING_ISSUE_TAG_RE = re.compile(r"\s*\(#\d+\)\s*$")
TRAILING_COMMIT_COUNT_RE = re.compile(r"\s*\(\d+\s+commits?\)\.?\s*$", re.IGNORECASE)


def clean_commit_summary_title(raw_title: str | None) -> str:
    """
    Turn a commit subject or PR title into one clean, plain-English sentence:
    strips conventional prefixes ('docs:', 'feat(api):'), trailing '(#12)',
    and merge commit boilerplate ('Merge pull request #3...').
    """
    if not raw_title:
        return ""
    first_line = raw_title.strip().splitlines()[0].strip()
    if not first_line or MERGE_COMMIT_TITLE_RE.match(first_line):
        return ""
    cleaned = CONVENTIONAL_PREFIX_RE.sub("", first_line).strip()
    cleaned = TRAILING_ISSUE_TAG_RE.sub("", cleaned).strip()
    cleaned = TRAILING_COMMIT_COUNT_RE.sub("", cleaned).strip()
    cleaned = cleaned.rstrip(" ;:-")
    if not cleaned:
        return ""
    # Capitalize the first character while keeping existing uppercase acronyms intact
    if cleaned[0].islower():
        cleaned = cleaned[0].upper() + cleaned[1:]
    if cleaned[-1] not in ".!?":
        cleaned += "."
    return cleaned


def _build_theme_summary_and_status(
    theme_id: str,
    label: str,
    commits: list[dict[str, Any]],
    related_prs: list[dict[str, Any]],
    related_issues: list[dict[str, Any]],
    cached_entry: dict[str, str] | None = None,
) -> tuple[str, str]:
    """
    Build one short, plain-English sentence summary and an honest status note.
    Never puts file names or '(N commits)' into the summary, strips 'docs:' / merge
    prefixes, and never calls a feature 'completed' without merged PR or closed issue evidence.
    """
    merged_prs = [pr for pr in related_prs if pr["state"] == "merged"]
    open_prs = [pr for pr in related_prs if pr["state"] == "open"]
    closed_issues = [iss for iss in related_issues if iss["is_closed"]]
    open_issues = [iss for iss in related_issues if not iss["is_closed"]]

    if merged_prs:
        nums = ", ".join(f"#{pr['number']}" for pr in merged_prs)
        status_note = f"Merged in PR {nums}"
    elif closed_issues:
        keys = ", ".join(iss["issue_key"] for iss in closed_issues)
        status_note = f"Closed {keys}"
    elif open_prs:
        nums = ", ".join(f"#{pr['number']}" for pr in open_prs)
        status_note = f"Open PR {nums}"
    elif open_issues:
        keys = ", ".join(iss["issue_key"] for iss in open_issues)
        status_note = f"Open issue {keys}"
    else:
        status_note = "Recorded in commit history (no PR evidence)"

    if cached_entry and theme_id != "other":
        cached_summary = (cached_entry.get("summary") or "").strip()
        cached_summary = TRAILING_COMMIT_COUNT_RE.sub("", cached_summary).strip()
        cached_summary = CONVENTIONAL_PREFIX_RE.sub("", cached_summary).strip()
        if cached_summary and cached_summary[-1] not in ".!?":
            cached_summary += "."
        # Guard against unverified "completed" claims even inside cached AI text
        if cached_summary and not (
            "completed" in cached_summary.lower() and not merged_prs and not closed_issues
        ):
            return cached_summary, status_note

    if theme_id == "other":
        summary = "Commits without enough clear evidence to group into a single theme."
        return summary, "Uncategorized"

    # Prefer non-vague, non-merge commit titles cleaned into a plain sentence
    cleaned_msgs = [
        clean_commit_summary_title(c["first_line"])
        for c in commits
        if c["first_line"] and not is_vague_message(c["first_line"])
    ]
    cleaned_msgs = [m for m in cleaned_msgs if m]

    if cleaned_msgs:
        return cleaned_msgs[0][:140].rstrip(" ,;:") + ("" if cleaned_msgs[0][:140].endswith((".", "!", "?")) else "."), status_note

    pr_titles = [
        clean_commit_summary_title(pr["title"])
        for pr in (merged_prs or related_prs)
    ]
    pr_titles = [t for t in pr_titles if t and not is_vague_message(t)]
    if pr_titles:
        return pr_titles[0][:140], status_note

    issue_titles = [
        clean_commit_summary_title(iss["summary"])
        for iss in related_issues
    ]
    issue_titles = [t for t in issue_titles if t]
    if issue_titles:
        return issue_titles[0][:140], status_note

    return f"Changes related to {label.lower()}.", status_note


def compute_timeline_fingerprint(
    commits: list[Any],
    prs: list[Any],
    issues: list[Any],
) -> str:
    payload = {
        "summary_format": "v2",
        "commits": [
            (
                c.sha,
                (c.message or "")[:120],
                bool(c.changed_files),
            )
            for c in sorted(commits, key=lambda x: x.sha)
        ],
        "prs": [(pr.number, pr.state, pr.title) for pr in sorted(prs, key=lambda x: x.number)],
        "issues": [(i.issue_key, i.status, i.summary) for i in sorted(issues, key=lambda x: x.issue_key)],
    }
    raw = json.dumps(payload, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


async def maybe_refine_theme_labels_with_ai(
    clusters: dict[str, list[dict[str, Any]]],
    prs_by_theme: dict[str, list[dict[str, Any]]],
    issues_by_theme: dict[str, list[dict[str, Any]]],
    llm_provider: Any | None,
) -> tuple[dict[str, dict[str, str]], str | None]:
    """
    Optionally ask the configured LLM to refine theme labels & one-line summaries
    using strictly real commit messages, changed file paths, and PR/issue titles.
    Never modifies the 'other' bucket and never marks features completed without evidence.
    """
    if llm_provider is None:
        return {}, None

    candidate_items = []
    for theme_id, commits in clusters.items():
        if theme_id == "other" or not commits:
            continue
        msgs = [c["first_line"][:120] for c in commits[:8] if c["first_line"]]
        files = sorted({f for c in commits for f in c["clean_files"]})[:10]
        prs = [
            f"PR #{p['number']} ({p['state']}): {p['title']}"
            for p in prs_by_theme.get(theme_id, [])
        ]
        issues = [
            f"Issue {i['issue_key']} ({i['status']}): {i['summary']}"
            for i in issues_by_theme.get(theme_id, [])
        ]
        candidate_items.append(
            {
                "theme_id": theme_id,
                "current_label": commits[0]["theme_label"],
                "commit_count": len(commits),
                "has_merged_pr_or_closed_issue": any(
                    p["state"] == "merged" for p in prs_by_theme.get(theme_id, [])
                )
                or any(i["is_closed"] for i in issues_by_theme.get(theme_id, [])),
                "commit_messages": msgs,
                "changed_files": files,
                "linked_prs": prs,
                "linked_issues": issues,
            }
        )

    if not candidate_items:
        return {}, None

    from app.core.llm import LLMMessage

    system_prompt = (
        "You summarize software feature themes for newcomers based strictly on commit messages, "
        "changed file paths, and linked PR/issue titles. Output a valid JSON object keyed by theme_id, "
        "where each value has {\"label\": \"2-4 word clear feature name\", \"summary\": \"one short plain-English sentence\"}. "
        "STRICT RULES: Use ONLY the supplied commit/PR/issue evidence. Never invent details. "
        "Do NOT mention file names, commit counts like '(1 commit)', conventional prefixes like 'docs:', "
        "or merge commit boilerplate like 'Merge pull request #3'. "
        "If evidence is sparse, return a cleaned-up plain sentence from the commit or PR title. "
        "Never use the word 'completed' unless has_merged_pr_or_closed_issue is true."
    )
    user_prompt = json.dumps(candidate_items, indent=2)

    try:
        resp = await llm_provider.complete(
            [
                LLMMessage("system", system_prompt),
                LLMMessage("user", user_prompt),
            ],
            temperature=0.1,
            max_tokens=1000,
        )
        content = (resp.content or "").strip()
        if content.startswith("```"):
            content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.DOTALL).strip()
        parsed = json.loads(content)
        if not isinstance(parsed, dict):
            return {}, None

        cleaned: dict[str, dict[str, str]] = {}
        allowed_completed = {
            item["theme_id"]: item["has_merged_pr_or_closed_issue"]
            for item in candidate_items
        }
        for tid, val in parsed.items():
            if tid not in allowed_completed or not isinstance(val, dict):
                continue
            label = str(val.get("label") or "").strip()[:60]
            summary = str(val.get("summary") or "").strip()[:260]
            if not allowed_completed[tid] and "completed" in summary.lower():
                continue
            if label and summary:
                cleaned[tid] = {"label": label, "summary": summary}
        return cleaned, getattr(resp, "model", None)
    except Exception:
        return {}, None


def build_project_timeline(
    *,
    project_id: str,
    project_name: str,
    github_repo: str | None,
    commits: list[Any],
    prs: list[Any],
    issues: list[Any],
    identity_matches: list[Any] | None = None,
    cached_theme_labels: dict[str, dict[str, str]] | None = None,
    ai_model_used: str | None = None,
    now: datetime | None = None,
    identities: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Build the full View 2 Timeline payload from real repository records.
    """
    ref_now = _ensure_utc(now or datetime.now(timezone.utc))

    # Deduplicate commits by SHA, preferring rows with changed_files and author_login populated
    dedup: dict[str, Any] = {}
    for c in commits:
        existing = dedup.get(c.sha)
        if existing is None:
            dedup[c.sha] = c
        else:
            existing_score = (1 if existing.changed_files else 0) + (1 if getattr(existing, "author_login", None) else 0)
            new_score = (1 if c.changed_files else 0) + (1 if getattr(c, "author_login", None) else 0)
            if new_score > existing_score:
                dedup[c.sha] = c
    unique_commits = sorted(
        dedup.values(),
        key=lambda c: _ensure_utc(c.committed_at),
        reverse=True,
    )

    if identities is None:
        identities = resolve_contributor_identities(
            unique_commits, prs, matches=identity_matches, now=ref_now
        )
    # Build lookup from raw login/email/name -> resolved contributor
    contributor_by_id = {c["id"]: c for c in identities["all_contributors"]}
    lookup_indexes = _build_pr_and_issue_indexes(prs, issues)

    def resolve_person_for_commit(commit: Any) -> dict[str, Any]:
        email = (getattr(commit, "author_email", None) or "").strip().lower()
        explicit_login = (getattr(commit, "author_login", None) or "").strip().lower() or None
        name = (getattr(commit, "author_name", None) or "Unknown").strip()
        from app.graph.insights import extract_github_noreply_login

        login = explicit_login or extract_github_noreply_login(email)
        candidates: list[str] = []
        if login:
            candidates.append(f"login:{login}")
        if email:
            candidates.append(f"email:{email}")
        candidates.append(f"name:{name.lower()}")

        for cand in candidates:
            if cand in contributor_by_id:
                return contributor_by_id[cand]
        for contrib in identities["all_contributors"]:
            if contrib["github_login"] and login and contrib["github_login"] == login:
                return contrib
            if name == contrib["name"] or name in contrib["aliases"]:
                return contrib
        return {
            "id": candidates[0],
            "name": name,
            "github_login": login,
        }

    repo_url_base = f"https://github.com/{github_repo}" if github_repo else None
    missing_files_count = 0
    enriched_commits: list[dict[str, Any]] = []

    for c in unique_commits:
        raw_files, files_fetched = parse_changed_files(getattr(c, "changed_files", None))
        if not files_fetched:
            missing_files_count += 1
        clean_files, _ = split_clean_and_noise_files(raw_files)
        linked_prs = _link_commit_to_prs(c, prs, indexes=lookup_indexes)
        linked_issues = _link_commit_to_issues(c, linked_prs, issues, indexes=lookup_indexes)
        theme_id, theme_label, evidence_reasons = classify_commit_theme(
            c, linked_prs, linked_issues
        )
        cached_override = (cached_theme_labels or {}).get(theme_id)
        final_label = (
            cached_override.get("label")
            if cached_override and theme_id != "other" and cached_override.get("label")
            else theme_label
        )
        person = resolve_person_for_commit(c)
        dt = _ensure_utc(c.committed_at)
        first_line = (c.message or "").splitlines()[0].strip() if c.message else "(no commit message)"

        enriched_commits.append(
            {
                "sha": c.sha,
                "short_sha": c.sha[:7],
                "message": c.message or "",
                "first_line": first_line,
                "committed_at": dt.isoformat(),
                "committed_at_dt": dt,
                "author_id": person["id"],
                "author_name": person["name"],
                "author_login": person.get("github_login"),
                "changed_files": clean_files[:20],
                "changed_files_total": len(raw_files),
                "clean_files": clean_files,
                "files_fetched": files_fetched,
                "github_url": f"{repo_url_base}/commit/{c.sha}" if repo_url_base else None,
                "theme_id": theme_id,
                "theme_label": final_label,
                "evidence_reasons": evidence_reasons,
                "linked_prs": [
                    {
                        "number": pr.number,
                        "title": pr.title,
                        "state": pr.state,
                        "url": f"{repo_url_base}/pull/{pr.number}" if repo_url_base else None,
                    }
                    for pr in linked_prs
                ],
                "linked_issues": [
                    {
                        "issue_key": iss.issue_key,
                        "summary": iss.summary,
                        "status": iss.status,
                        "is_closed": bool(iss.is_closed),
                        "url": iss.url,
                    }
                    for iss in linked_issues
                ],
            }
        )

    if not enriched_commits:
        return {
            "project_id": project_id,
            "project_name": project_name,
            "github_repo": github_repo,
            "total_commits": 0,
            "missing_files_count": 0,
            "other_commits_count": 0,
            "ai_labels_used": bool(cached_theme_labels),
            "ai_model": ai_model_used,
            "themes_summary": [],
            "filters": {"themes": [], "people": []},
            "items": [],
        }

    # Partition into calendar months newest first, splitting busy months into weeks
    commits_by_month: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
    for item in enriched_commits:
        dt = item["committed_at_dt"]
        commits_by_month[(dt.year, dt.month)].append(item)

    periods_raw: list[dict[str, Any]] = []
    for year, month in sorted(commits_by_month.keys(), reverse=True):
        m_commits = commits_by_month[(year, month)]
        sample_dt = m_commits[0]["committed_at_dt"]
        m_start, m_end = _month_bounds(sample_dt)
        if len(m_commits) >= BUSY_MONTH_COMMIT_THRESHOLD:
            periods_raw.extend(_split_busy_month_into_weeks(m_start, m_end, m_commits))
        else:
            periods_raw.append(
                {
                    "id": f"{year:04d}-{month:02d}",
                    "label": sample_dt.strftime("%B %Y"),
                    "granularity": "month",
                    "start_date": m_start.date().isoformat(),
                    "end_date": m_end.date().isoformat(),
                    "commits": m_commits,
                }
            )

    # Assemble theme cards inside each period + insert explicit inactive gaps
    timeline_items: list[dict[str, Any]] = []
    overall_theme_counts: Counter[str] = Counter()
    theme_labels_by_id: dict[str, str] = {}
    people_map: dict[str, dict[str, Any]] = {}

    # Check if there is an ongoing inactive gap between ref_now and the newest commit
    newest_dt = enriched_commits[0]["committed_at_dt"]
    ongoing_gap_days = (ref_now - newest_dt).days
    if ongoing_gap_days >= INACTIVE_GAP_DAYS_THRESHOLD:
        timeline_items.append(
            {
                "kind": "gap",
                "id": f"gap-{newest_dt.date().isoformat()}-{ref_now.date().isoformat()}",
                "days": ongoing_gap_days,
                "label": (
                    f"No activity in the last {pluralize(ongoing_gap_days, 'day')} "
                    f"({pluralize(ongoing_gap_days // 7, 'week')})"
                ),
                "start_date": newest_dt.date().isoformat(),
                "end_date": ref_now.date().isoformat(),
            }
        )

    for idx, period in enumerate(periods_raw):
        p_commits = sorted(
            period["commits"],
            key=lambda c: c["committed_at_dt"],
            reverse=True,
        )
        theme_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for c in p_commits:
            theme_groups[c["theme_id"]].append(c)
            overall_theme_counts[c["theme_id"]] += 1
            theme_labels_by_id[c["theme_id"]] = c["theme_label"]
            people_map[c["author_id"]] = {
                "id": c["author_id"],
                "name": c["author_name"],
                "github_login": c["author_login"],
            }

        theme_cards: list[dict[str, Any]] = []
        # Order cards within a period by newest activity date, keeping "Other" last
        ordered_theme_ids = sorted(
            theme_groups.keys(),
            key=lambda tid: (
                1 if tid == "other" else 0,
                -max(c["committed_at_dt"].timestamp() for c in theme_groups[tid]),
                theme_labels_by_id[tid].casefold(),
            ),
        )

        for tid in ordered_theme_ids:
            t_commits = theme_groups[tid]
            label = theme_labels_by_id[tid]
            card_people = sorted(
                {
                    c["author_id"]: {
                        "id": c["author_id"],
                        "name": c["author_name"],
                        "github_login": c["author_login"],
                    }
                    for c in t_commits
                }.values(),
                key=lambda p: p["name"].casefold(),
            )
            card_prs = list(
                {
                    pr["number"]: pr
                    for c in t_commits
                    for pr in c["linked_prs"]
                }.values()
            )
            card_issues = list(
                {
                    iss["issue_key"]: iss
                    for c in t_commits
                    for iss in c["linked_issues"]
                }.values()
            )
            summary_text, status_note = _build_theme_summary_and_status(
                tid,
                label,
                t_commits,
                card_prs,
                card_issues,
                cached_entry=(cached_theme_labels or {}).get(tid),
            )
            t_dates = [c["committed_at_dt"] for c in t_commits]
            theme_cards.append(
                {
                    "theme_id": tid,
                    "label": label,
                    "summary": summary_text,
                    "status_note": status_note,
                    "date_start": min(t_dates).date().isoformat(),
                    "date_end": max(t_dates).date().isoformat(),
                    "commit_count": len(t_commits),
                    "people": card_people,
                    "related_prs": sorted(card_prs, key=lambda x: x["number"]),
                    "related_issues": sorted(card_issues, key=lambda x: x["issue_key"]),
                    "commits": [
                        {
                            "sha": c["sha"],
                            "short_sha": c["short_sha"],
                            "message": c["message"],
                            "first_line": c["first_line"],
                            "committed_at": c["committed_at"],
                            "author_id": c["author_id"],
                            "author_name": c["author_name"],
                            "author_login": c["author_login"],
                            "changed_files": c["changed_files"],
                            "changed_files_total": c["changed_files_total"],
                            "files_fetched": c["files_fetched"],
                            "github_url": c["github_url"],
                            "evidence_reasons": c["evidence_reasons"],
                            "linked_pr_numbers": sorted(
                                pr["number"] for pr in c["linked_prs"]
                            ),
                            "linked_issue_keys": sorted(
                                iss["issue_key"] for iss in c["linked_issues"]
                            ),
                        }
                        for c in t_commits
                    ],
                }
            )

        timeline_items.append(
            {
                "kind": "period",
                "id": period["id"],
                "label": period["label"],
                "granularity": period["granularity"],
                "start_date": period["start_date"],
                "end_date": period["end_date"],
                "commit_count": len(p_commits),
                "themes": theme_cards,
            }
        )

        # Check gap between this (newer) period's earliest commit and next (older) period's newest commit
        if idx + 1 < len(periods_raw):
            newer_earliest = min(c["committed_at_dt"] for c in p_commits)
            older_newest = max(
                c["committed_at_dt"] for c in periods_raw[idx + 1]["commits"]
            )
            gap_days = (newer_earliest - older_newest).days
            if gap_days >= INACTIVE_GAP_DAYS_THRESHOLD:
                timeline_items.append(
                    {
                        "kind": "gap",
                        "id": f"gap-{older_newest.date().isoformat()}-{newer_earliest.date().isoformat()}",
                        "days": gap_days,
                        "label": (
                            f"Inactive gap — {pluralize(gap_days, 'day')} "
                            f"({pluralize(gap_days // 7, 'week')}) with no recorded commits"
                        ),
                        "start_date": older_newest.date().isoformat(),
                        "end_date": newer_earliest.date().isoformat(),
                    }
                )

    themes_summary = sorted(
        [
            {
                "id": tid,
                "label": theme_labels_by_id[tid],
                "commit_count": count,
            }
            for tid, count in overall_theme_counts.items()
        ],
        key=lambda t: (1 if t["id"] == "other" else 0, -t["commit_count"], t["label"].casefold()),
    )

    people_filter = sorted(people_map.values(), key=lambda p: p["name"].casefold())

    return {
        "project_id": project_id,
        "project_name": project_name,
        "github_repo": github_repo,
        "total_commits": len(enriched_commits),
        "missing_files_count": missing_files_count,
        "other_commits_count": overall_theme_counts.get("other", 0),
        "ai_labels_used": bool(cached_theme_labels),
        "ai_model": ai_model_used,
        "themes_summary": themes_summary,
        "filters": {
            "themes": themes_summary,
            "people": people_filter,
        },
        "items": timeline_items,
    }
