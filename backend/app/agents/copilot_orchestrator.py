"""
Copilot Orchestrator — Unified Multi-Agent & Project Intelligence Reasoning.
"""

import difflib
from datetime import datetime, timezone
import json
import re
import time
from typing import Any
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.graph_agent import GraphAgent
from app.agents.project_intelligence import (
    format_compact_llm_context,
    infer_project_purpose_and_stack,
    load_and_build_project_intelligence,
    retrieve_query_context,
)
from app.agents.repository_agent import RepositoryAgent
from app.agents.sprint_agent import SprintAgent
from app.core.config import get_settings
from app.core.llm import LLMMessage, get_llm_provider
from app.core.logging import get_logger
from app.graph.insights import pluralize, resolve_contributor_identities
from app.ingestion.github_client import GitHubClient
from app.models.engineering import Commit, Issue, Project, PullRequest
from app.models.workspace import Integration
from app.schemas.copilot import (
    ChatMessage,
    CopilotChatRequest,
    CopilotChatResponse,
    CopilotEvidence,
    CopilotKeyFact,
    CopilotPendingAction,
    CopilotProofCard,
)

logger = get_logger(__name__)
settings = get_settings()
_LLM_AUTH_BACKOFF: dict[tuple[str, str], float] = {}

WORKSPACE_SCOPE_CUES_RE = re.compile(
    r"\b(all projects|every project|across projects|across the workspace|"
    r"compare projects|which project|workspace overview|workspace summary)\b",
    re.IGNORECASE,
)


def _fmt_date(iso_str: str | None) -> str:
    if not iso_str:
        return "Unknown"
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        return dt.strftime("%b %d, %Y")
    except Exception:
        return iso_str[:10]


def _clean_prose_text(value: Any, max_len: int = 320) -> str:
    """Clean HTML comments, badges, Markdown headings, and bot trailers for fluent verbal prose."""
    raw = str(value or "")
    # Remove HTML comments (including truncated trailing tags), bot trail links, HTML tags, and markdown images
    raw = re.sub(r"<!--.*?(?:-->|$)", " ", raw, flags=re.DOTALL)
    raw = re.sub(r"\[[^\]]*\]\(https?://entire\.com/[^)]+\)", " ", raw, flags=re.IGNORECASE)
    raw = re.sub(r"_?Requested by\s+\*\*[^*]+\*\*\s*·\s*\[project thread\]\([^)]+\)_?", " ", raw, flags=re.IGNORECASE)
    raw = re.sub(r"https?://entire\.com/\S+", " ", raw, flags=re.IGNORECASE)
    raw = re.sub(r"<[^>]+>", " ", raw)
    raw = re.sub(r"!\[[^\]]*\]\([^)]+\)", " ", raw)
    # Replace ASCII control characters (e.g. stray backspace/formfeed in ingested text) safely
    raw = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]+", "", raw)
    # Remove noisy standalone section headers & checklist markers from ingested GitHub issues/PRs
    cleaned_lines: list[str] = []
    for line in raw.splitlines():
        s = re.sub(r"^\s*>\s*", "", line.strip())
        s = re.sub(r"^#{1,6}\s+", "", s)
        s = re.sub(r"^[-*+]\s+\[[ xX]\]\s*", "", s)
        s = re.sub(r"^[-*+]\s+", "", s)
        s = s.replace("|", "\\|").strip()
        if s and s.lower() not in {"context", "acceptance criteria", "description", "notes", "tasks", "summary", "---"}:
            cleaned_lines.append(s)
    text = "; ".join(cleaned_lines)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        cut = text[: max_len - 1].rsplit(" ", 1)[0]
        text = (cut or text[: max_len - 1]).rstrip(" ,;:-") + "…"
    return text


def _md_cell(value: Any, max_len: int = 120) -> str:
    """Sanitize inline text for Markdown table cells."""
    text = _clean_prose_text(value, max_len=max_len)
    return text or "—"


def _md_link(label: str, url: str | None) -> str:
    return f"[{label}]({url})" if url else label


class CopilotOrchestrator:
    """Coordinates Project Intelligence, Repository, Sprint, and Graph analysis."""

    def __init__(self, db: AsyncSession):
        self.db = db
        self.repo_agent = RepositoryAgent(db)
        self.sprint_agent = SprintAgent(db)
        self.graph_agent = GraphAgent(db)

    async def answer(
        self,
        workspace_id: Any,
        request: CopilotChatRequest,
    ) -> CopilotChatResponse:
        """Process user message and return grounded, comprehensive engineering reasoning."""
        user_msg = request.message.strip()
        project_id = request.project_id

        p_res = await self.db.execute(select(Project).where(Project.workspace_id == workspace_id))
        all_projects = list(p_res.scalars().all())

        if not all_projects:
            return CopilotChatResponse(
                answer=(
                    "No projects were found in this workspace yet. "
                    "Create a project on the **Projects** page and connect GitHub or Jira to get started."
                ),
                suggested_followups=[
                    "How do I connect a GitHub repository?",
                    "How do I link Jira?",
                ],
            )

        # Workspace-wide intent overrides single selection only when explicitly requested
        force_workspace_wide = bool(WORKSPACE_SCOPE_CUES_RE.search(user_msg)) and len(all_projects) > 1
        workspace_projects_meta = [
            {
                "id": str(p.id),
                "name": p.name,
                "github_repo": p.github_repo_full_name,
                "synced_at": p.synced_at.isoformat() if p.synced_at else None,
            }
            for p in all_projects
        ]

        active_project: Project | None = None
        if not force_workspace_wide:
            # First check if user explicitly named another project in text when All Projects or cross-referencing
            named_project = self._match_project_in_text(all_projects, user_msg)
            if project_id:
                active_project = next(
                    (p for p in all_projects if str(p.id) == str(project_id)),
                    None,
                )
                if named_project and active_project and named_project.id != active_project.id:
                    # User explicitly asked about a different project by name
                    active_project = named_project
            elif named_project:
                active_project = named_project
            elif len(all_projects) == 1:
                active_project = all_projects[0]

        if not active_project:
            return await self._answer_workspace_wide(
                all_projects,
                user_msg,
                request.conversation_history,
            )

        # Build unified Project Intelligence sequentially on AsyncSession, then query Neo4j
        intelligence = await load_and_build_project_intelligence(
            self.db,
            active_project,
            workspace_id=workspace_id,
            include_live_github=True,
        )
        graph_data = await self.graph_agent.get_graph_summary(
            str(active_project.id), search_term=user_msg
        )

        # Derive compatible legacy agent dicts from unified intelligence for backward compatibility
        repo_data = self._build_repo_compat_dict(intelligence)
        sprint_data = self._build_sprint_compat_dict(intelligence)

        retrieval = retrieve_query_context(
            intelligence,
            user_msg,
            request.conversation_history,
        )

        evidence = self._extract_relevant_evidence(
            intelligence=intelligence,
            retrieval=retrieval,
            graph_data=graph_data,
        )

        explorer_counts = intelligence["explorer_graph"]["counts"]
        explorer_nodes = sum(
            explorer_counts.get(k, 0)
            for k in ("person", "theme", "pr", "commit", "issue", "file")
        )
        explorer_edges = explorer_counts.get("edges", 0)
        neo4j_nodes = graph_data.get("total_nodes", 0)
        neo4j_rels = graph_data.get("total_relationships", 0)

        total_nodes = neo4j_nodes if neo4j_nodes > 0 else explorer_nodes
        total_rels = neo4j_rels if neo4j_nodes > 0 else explorer_edges
        graph_available = bool(
            graph_data.get("neo4j_available") or total_nodes > 0
        )

        intents_list = retrieval.get("intents", [])
        followups = self._generate_followups(
            query=user_msg,
            repo_data=repo_data,
            sprint_data=sprint_data,
            graph_data=graph_data,
            intelligence=intelligence,
            retrieval=retrieval,
        )

        # Direct action / live-diff flows (push_commit & track_changes)
        if "push_commit" in intents_list:
            draft_answer, pending_action, draft_proofs = await self._handle_push_commit_draft(
                workspace_id=workspace_id,
                project=active_project,
                user_msg=user_msg,
                intelligence=intelligence,
                retrieval=retrieval,
            )
            ui_meta = self._build_structured_ui_payload(
                user_msg=user_msg,
                full_answer=draft_answer,
                intelligence=intelligence,
                retrieval=retrieval,
                graph_data=graph_data,
                workspace_projects=workspace_projects_meta,
            )
            if draft_proofs:
                ui_meta["proofs"] = draft_proofs
            if pending_action:
                ui_meta["verdict_badge"] = "Commit Draft Ready"
                ui_meta["verdict_tone"] = "info"
                ui_meta["verdict_title"] = pending_action.title
            else:
                ui_meta["verdict_badge"] = "Git Commit Assistant"
                ui_meta["verdict_tone"] = "info"
            return CopilotChatResponse(
                answer=draft_answer,
                pending_action=pending_action,
                project_id=str(active_project.id),
                project_name=active_project.name,
                graph_available=graph_available,
                graph_nodes_count=total_nodes,
                graph_relationships_count=total_rels,
                evidence=evidence[:8],
                suggested_followups=followups,
                **ui_meta,
            )

        if "track_changes" in intents_list:
            track_answer, track_proofs = await self._handle_track_changes(
                workspace_id=workspace_id,
                project=active_project,
                user_msg=user_msg,
                intelligence=intelligence,
                retrieval=retrieval,
            )
            ui_meta = self._build_structured_ui_payload(
                user_msg=user_msg,
                full_answer=track_answer,
                intelligence=intelligence,
                retrieval=retrieval,
                graph_data=graph_data,
                workspace_projects=workspace_projects_meta,
            )
            ui_meta["verdict_badge"] = "Live Change Tracker"
            ui_meta["verdict_tone"] = "positive" if "up to date" in track_answer.lower() else "info"
            ui_meta["verdict_title"] = f"Live GitHub change & diff check for {active_project.name}"
            if track_proofs:
                ui_meta["proofs"] = track_proofs
            return CopilotChatResponse(
                answer=track_answer,
                project_id=str(active_project.id),
                project_name=active_project.name,
                graph_available=graph_available,
                graph_nodes_count=total_nodes,
                graph_relationships_count=total_rels,
                evidence=evidence[:8],
                suggested_followups=followups,
                **ui_meta,
            )

        is_unsynced_repo = (
            intelligence["overview"]["total_commits"] == 0
            and intelligence["overview"]["total_prs"] == 0
            and intelligence["overview"]["total_issues"] == 0
        )
        should_force_extractive = bool(
            retrieval.get("asks_runtime_secret")
            or (
                retrieval.get("unmatched_explicit_file")
                and not retrieval.get("matched_commits")
                and not retrieval.get("matched_prs")
                and not retrieval.get("matched_issues")
            )
            or (is_unsynced_repo and "workspace_meta" not in intents_list)
        )

        llm_answer = (
            None
            if should_force_extractive
            else await self._try_llm_completion(
                user_msg=user_msg,
                active_project=active_project,
                repo_data=repo_data,
                sprint_data=sprint_data,
                graph_data=graph_data,
                conversation_history=request.conversation_history,
                intelligence=intelligence,
                retrieval=retrieval,
            )
        )

        if llm_answer:
            ui_meta = self._build_structured_ui_payload(
                user_msg=user_msg,
                full_answer=llm_answer,
                intelligence=intelligence,
                retrieval=retrieval,
                graph_data=graph_data,
                workspace_projects=workspace_projects_meta,
            )
            return CopilotChatResponse(
                answer=llm_answer,
                project_id=str(active_project.id),
                project_name=active_project.name,
                graph_available=graph_available,
                graph_nodes_count=total_nodes,
                graph_relationships_count=total_rels,
                evidence=evidence[:8],
                suggested_followups=followups,
                **ui_meta,
            )

        extractive_answer = self._extractive_reasoning(
            user_msg=user_msg,
            project=active_project,
            repo_data=repo_data,
            sprint_data=sprint_data,
            graph_data=graph_data,
            intelligence=intelligence,
            retrieval=retrieval,
            conversation_history=request.conversation_history,
            workspace_projects=workspace_projects_meta,
        )
        ui_meta = self._build_structured_ui_payload(
            user_msg=user_msg,
            full_answer=extractive_answer,
            intelligence=intelligence,
            retrieval=retrieval,
            graph_data=graph_data,
            workspace_projects=workspace_projects_meta,
        )

        return CopilotChatResponse(
            answer=extractive_answer,
            project_id=str(active_project.id),
            project_name=active_project.name,
            graph_available=graph_available,
            graph_nodes_count=total_nodes,
            graph_relationships_count=total_rels,
            evidence=evidence[:8],
            suggested_followups=followups,
            **ui_meta,
        )

    @staticmethod
    def _match_project_in_text(projects: list[Project], text: str) -> Project | None:
        low = text.lower()
        # Sort longest name first so more specific names match cleanly
        for p in sorted(projects, key=lambda x: len(x.name or ""), reverse=True):
            pname = (p.name or "").strip().lower()
            if pname and re.search(rf"\b{re.escape(pname)}\b", low):
                return p
            if p.jira_project_key and re.search(rf"\b{re.escape(p.jira_project_key.lower())}\b", low):
                return p
            if p.github_repo_full_name and p.github_repo_full_name.lower() in low:
                return p
        return None

    @staticmethod
    def _build_repo_compat_dict(intelligence: dict[str, Any]) -> dict[str, Any]:
        ov = intelligence["overview"]
        proj = intelligence["project"]
        commits_cat = intelligence["commits_catalog"]
        prs_cat = intelligence["prs_catalog"]
        people = intelligence["people"]["active_people"] + intelligence["people"]["earlier_people"]
        commit_counts = intelligence["commit_count_by_person"]
        contributors = [
            {
                "id": p["id"],
                "name": p["name"],
                "email": f"@{p['github_login']}" if p.get("github_login") else "",
                "github_login": p.get("github_login"),
                "aliases": p.get("aliases", []),
                "commits": commit_counts.get(p["id"], 0),
                "active_last_30d": p["active_last_30d"],
            }
            for p in people
        ]
        contributors.sort(key=lambda c: (-c["commits"], c["name"].casefold()))

        return {
            "project_name": proj["name"],
            "github_repo": proj["github_repo"],
            "default_branch": proj["default_branch"],
            "synced_at": proj["synced_at"],
            "total_commits": ov["total_commits"],
            "commits_last_7d": ov["commits_last_7d"],
            "contributors": contributors,
            "recent_commits": [
                {
                    "sha": c["short_sha"],
                    "full_sha": c["sha"],
                    "message": c["message"],
                    "author": c["author_name"],
                    "email": c["author_email"],
                    "branch": c["branch"],
                    "committed_at": c["committed_at"],
                    "additions": c["additions"],
                    "deletions": c["deletions"],
                }
                for c in commits_cat[:15]
            ],
            "total_prs": ov["total_prs"],
            "open_prs": ov["open_prs"],
            "merged_prs": ov["merged_prs"],
            "closed_prs": ov["closed_prs"],
            "recent_prs": [
                {
                    "number": pr["number"],
                    "title": pr["title"],
                    "state": pr["state"],
                    "author": pr["author_name"],
                    "base_branch": pr["base_branch"],
                    "head_branch": pr["head_branch"],
                    "review_count": pr["review_count"],
                }
                for pr in prs_cat[:15]
            ],
            "active_branches": ov["active_branches"],
            "top_modified_files": [
                {"path": f["path"], "count": f["modifications"]}
                for f in intelligence["files_catalog"][:12]
            ],
        }

    @staticmethod
    def _build_sprint_compat_dict(intelligence: dict[str, Any]) -> dict[str, Any]:
        issues_cat = intelligence["issues_catalog"]
        open_iss = [i for i in issues_cat if not i["is_closed"]]
        high_kw = {"high", "highest", "blocker", "critical", "urgent"}
        blockers = [
            i
            for i in open_iss
            if (i.get("priority") or "").lower() in high_kw
            or "block" in i["summary"].lower()
            or "security" in i["summary"].lower()
        ]
        return {
            "jira_project_key": intelligence["project"]["jira_project_key"],
            "total_issues": len(issues_cat),
            "open_issues": len(open_iss),
            "closed_issues": len(issues_cat) - len(open_iss),
            "blockers_count": len(blockers),
            "blockers": [
                {
                    "key": b["issue_key"],
                    "summary": b["summary"],
                    "priority": b.get("priority") or "Normal",
                    "status": b["status"],
                    "assignee": b.get("assignee"),
                }
                for b in blockers[:8]
            ],
            "sample_open_issues": [
                {
                    "key": i["issue_key"],
                    "summary": i["summary"],
                    "status": i["status"],
                    "priority": i.get("priority") or "Normal",
                    "assignee": i.get("assignee") or "Unassigned",
                    "source": i.get("source", "github"),
                    "is_closed": i["is_closed"],
                }
                for i in open_iss[:12]
            ],
        }

    async def _try_llm_completion(
        self,
        user_msg: str,
        active_project: Project,
        repo_data: dict[str, Any],
        sprint_data: dict[str, Any],
        graph_data: dict[str, Any],
        conversation_history: list[ChatMessage],
        intelligence: dict[str, Any] | None = None,
        retrieval: dict[str, Any] | None = None,
    ) -> str | None:
        """Call configured LLM provider with grounded Project Intelligence context."""
        provider_override = None
        if settings.LLM_PROVIDER == "openai" and (
            not settings.OPENAI_API_KEY or "your-openai-api-key" in settings.OPENAI_API_KEY
        ):
            if settings.GEMINI_API_KEY and "your-" not in settings.GEMINI_API_KEY:
                from app.core.llm import GeminiProvider
                provider_override = GeminiProvider()
            elif settings.ANTHROPIC_API_KEY and "your-" not in settings.ANTHROPIC_API_KEY:
                from app.core.llm import AnthropicProvider
                provider_override = AnthropicProvider()
            else:
                return None
        elif settings.LLM_PROVIDER == "anthropic" and (
            not settings.ANTHROPIC_API_KEY or "your-anthropic-api-key" in settings.ANTHROPIC_API_KEY
        ):
            if settings.GEMINI_API_KEY and "your-" not in settings.GEMINI_API_KEY:
                from app.core.llm import GeminiProvider
                provider_override = GeminiProvider()
            elif settings.OPENAI_API_KEY and "your-" not in settings.OPENAI_API_KEY:
                from app.core.llm import OpenAIProvider
                provider_override = OpenAIProvider()
            else:
                return None
        elif settings.LLM_PROVIDER == "gemini" and (
            not getattr(settings, "GEMINI_API_KEY", "") or "your-" in getattr(settings, "GEMINI_API_KEY", "")
        ):
            return None

        system_prompt = self._build_system_prompt(
            active_project,
            repo_data,
            sprint_data,
            graph_data,
            intelligence=intelligence,
            retrieval=retrieval,
        )

        messages = [LLMMessage(role="system", content=system_prompt)]
        for hist in conversation_history[-8:]:
            messages.append(LLMMessage(role=hist.role, content=hist.content))
        messages.append(LLMMessage(role="user", content=user_msg))

        active_key = (
            settings.OPENAI_API_KEY
            if settings.LLM_PROVIDER == "openai"
            else (settings.GEMINI_API_KEY if settings.LLM_PROVIDER == "gemini" else settings.ANTHROPIC_API_KEY)
        ) or ""
        backoff_key = (settings.LLM_PROVIDER, active_key[:12])
        if _LLM_AUTH_BACKOFF.get(backoff_key, 0.0) > time.monotonic():
            return None

        try:
            provider = provider_override or get_llm_provider()
            res = await provider.complete(messages=messages, temperature=0.35, max_tokens=1600)
            if res and res.content.strip():
                candidate = res.content.strip()
                if intelligence is not None:
                    ok, violations = self._verify_llm_answer(
                        user_msg=user_msg,
                        llm_text=candidate,
                        intelligence=intelligence,
                        retrieval=retrieval,
                    )
                    if not ok:
                        logger.warning(
                            "Rejected unverified LLM answer for %s (%s); using deterministic grounded reasoning.",
                            active_project.name,
                            "; ".join(violations[:4]),
                        )
                        return None
                    candidate = self._append_coverage_note_if_partial(
                        candidate, intelligence=intelligence, retrieval=retrieval
                    )
                return candidate
        except Exception as exc:
            err_s = str(exc).lower()
            if "401" in err_s or "403" in err_s or "unauthorized" in err_s or "invalid api key" in err_s:
                _LLM_AUTH_BACKOFF[backoff_key] = time.monotonic() + 600.0
            logger.warning("LLM provider complete() failed, using deterministic reasoning: %s", exc)
        return None

    _ALLOWED_ISSUE_KEY_PREFIXES = frozenset({
        "UTF", "SHA", "MD", "HTTP", "HTTPS", "TLS", "SSL", "AES", "RSA",
        "EC", "RS", "HS", "PS", "ISO", "RFC", "PEP", "CVE", "CWE", "EIP",
        "EC2", "S3", "GPT", "CLAUDE", "GEMINI", "LLAMA", "OAUTH", "API",
        "CI", "CD", "PR", "ID", "IO", "OS", "DB", "UI", "UX", "V1", "V2",
    })
    _CODE_FILE_EXT_RE = re.compile(
        r"\.(?:py|ts|tsx|js|jsx|mjs|cjs|rs|go|java|rb|cpp|cc|c|h|hpp|sql|yml|yaml|json|toml|md|sh|dockerfile)$",
        re.IGNORECASE,
    )

    @classmethod
    def _verify_llm_answer(
        cls,
        *,
        user_msg: str,
        llm_text: str,
        intelligence: dict[str, Any],
        retrieval: dict[str, Any] | None = None,
    ) -> tuple[bool, list[str]]:
        """Validate LLM-cited PRs, issues, SHAs, file paths, and health claims against real data."""
        violations: list[str] = []
        stripped = re.sub(r"https?://[^\s)\]>]+", " ", llm_text)
        user_lower = user_msg.lower()

        prs_cat = intelligence.get("prs_catalog", [])
        issues_cat = intelligence.get("issues_catalog", [])
        commits_cat = intelligence.get("commits_catalog", [])
        files_cat = intelligence.get("files_catalog", [])
        proj = intelligence.get("project", {})
        health = intelligence.get("health", {})

        valid_nums: set[int] = {int(pr["number"]) for pr in prs_cat if pr.get("number") is not None}
        valid_nums.update(
            int(i["issue_key"].lstrip("#"))
            for i in issues_cat
            if str(i.get("issue_key", "")).lstrip("#").isdigit()
        )
        valid_nums.update(int(m) for m in re.findall(r"#(\d+)\b", user_msg))

        for m in re.finditer(
            r"(?:(?:PR|pull\s+request|issue|bug|ticket)\s*#?\s*|(?<![A-Za-z0-9_&/])#)(\d{1,6})(?![A-Fa-f0-9])",
            stripped,
            re.IGNORECASE,
        ):
            num = int(m.group(1))
            if num not in valid_nums:
                violations.append(f"Unverified PR/Issue #{num}")

        valid_jira_keys = {
            str(i.get("issue_key", "")).upper()
            for i in issues_cat
            if i.get("issue_key")
        } | {k.upper() for k in re.findall(r"\b[A-Z][A-Z0-9]{1,9}-\d{1,6}\b", user_msg)}
        for m in re.finditer(r"\b([A-Z][A-Z0-9]{1,9}-\d{1,6})\b", stripped):
            key = m.group(1).upper()
            prefix = key.split("-", 1)[0]
            if prefix in cls._ALLOWED_ISSUE_KEY_PREFIXES:
                continue
            if key not in valid_jira_keys:
                violations.append(f"Unverified issue key {key}")

        all_shas = [str(c.get("sha") or "").lower() for c in commits_cat if c.get("sha")]
        all_shas.extend(
            str(pr.get("merge_commit_sha") or "").lower()
            for pr in prs_cat
            if pr.get("merge_commit_sha")
        )
        for m in re.finditer(r"(?<![A-Fa-f0-9-])([0-9a-f]{7,40})(?![A-Fa-f0-9-])", stripped):
            cand = m.group(1).lower()
            if not (any(ch.isdigit() for ch in cand) and any(ch in "abcdef" for ch in cand)):
                continue
            if cand in user_lower:
                continue
            if not any(sha.startswith(cand) for sha in all_shas):
                violations.append(f"Unverified commit SHA {cand}")

        known_paths_lower = {str(f.get("path") or "").lower() for f in files_cat if f.get("path")}
        known_basenames_lower = {p.rsplit("/", 1)[-1] for p in known_paths_lower}
        known_dirs_lower = {p.rsplit("/", 1)[0] for p in known_paths_lower if "/" in p}
        allowed_slugs = {
            str(proj.get("github_repo") or "").lower(),
            str(proj.get("default_branch") or "").lower(),
            *(str(pr.get("head_branch") or "").lower() for pr in prs_cat),
            *(str(pr.get("base_branch") or "").lower() for pr in prs_cat),
        }
        allowed_slugs.discard("")
        corpus_mentions = " ".join(
            [user_lower]
            + [str(c.get("message") or "").lower() for c in commits_cat[:200]]
            + [str(pr.get("title") or "").lower() for pr in prs_cat[:100]]
        )

        for m in re.finditer(r"`([A-Za-z0-9_.\-/]{3,160})`", stripped):
            cand = m.group(1).strip()
            cand_low = cand.lower()
            if cand_low.startswith("http") or "://" in cand_low:
                continue
            looks_like_file = bool(
                cls._CODE_FILE_EXT_RE.search(cand_low)
                or ("/" in cand_low and not cand_low.startswith("/") and " " not in cand_low)
            )
            if not looks_like_file:
                continue
            dir_norm = cand_low.rstrip("/")
            if (
                cand_low in user_lower
                or cand_low in allowed_slugs
                or cand_low in known_paths_lower
                or cand_low in known_basenames_lower
                or any(p.endswith(f"/{cand_low}") for p in known_paths_lower)
                or any(d == dir_norm or d.startswith(f"{dir_norm}/") for d in known_dirs_lower)
                or cand_low in corpus_mentions
            ):
                continue
            violations.append(f"Unverified file reference `{cand}`")

        # Prevent claiming unknown GitHub health checks passed cleanly
        unknown_checks = [
            c for c in health.get("cards", []) if c.get("status") == "unknown"
        ]
        if unknown_checks and retrieval and "health" in retrieval.get("intents", []):
            low_out = stripped.lower()
            if any(
                phrase in low_out
                for phrase in (
                    "all github health checks passed",
                    "all checks are good",
                    "branch protection is enabled",
                )
            ):
                violations.append("Contradicts unknown/failing GitHub health check")

        return (len(violations) == 0, violations)

    @staticmethod
    def _append_coverage_note_if_partial(
        answer_text: str,
        *,
        intelligence: dict[str, Any],
        retrieval: dict[str, Any] | None = None,
    ) -> str:
        """Append honest file-diff / capped-history disclosure when partial coverage may affect negatives."""
        ov = intelligence.get("overview", {})
        tl = intelligence.get("timeline", {})
        missing_files = int(tl.get("missing_files_count", 0) or 0)
        total_commits = int(ov.get("total_commits", 0) or 0)
        intents = set((retrieval or {}).get("intents", []))
        relevant = bool(
            {"files", "coupling_blast_radius", "subsystem_risk", "topic_search"} & intents
            or (retrieval and retrieval.get("unmatched_explicit_file"))
        )
        if not relevant or (missing_files <= 0 and total_commits < 4500):
            return answer_text
        if "coverage note" in answer_text.lower() or "missing file" in answer_text.lower():
            return answer_text
        notes: list[str] = []
        if missing_files > 0:
            synced_with_files = max(0, total_commits - missing_files)
            notes.append(
                f"file-level change diffs are currently synced for {synced_with_files} of {total_commits} commits ({missing_files} older commits have message/author metadata only)"
            )
        if total_commits >= 4500:
            notes.append(
                f"repository history was capped at {total_commits} synced commits"
            )
        return (
            answer_text.rstrip()
            + "\n\n> **Coverage Note:** "
            + "; ".join(notes).capitalize()
            + "."
        )

    def _build_system_prompt(
        self,
        project: Project,
        repo_data: dict[str, Any],
        sprint_data: dict[str, Any],
        graph_data: dict[str, Any],
        intelligence: dict[str, Any] | None = None,
        retrieval: dict[str, Any] | None = None,
    ) -> str:
        """Build strict, evidence-grounded system context covering all 6 intelligence views."""
        if intelligence is not None and retrieval is not None:
            context_payload = format_compact_llm_context(
                intelligence, retrieval, neo4j_summary=graph_data
            )
            context_json = json.dumps(context_payload, indent=2, default=str)
        else:
            context_json = json.dumps(
                {
                    "project": {
                        "name": project.name,
                        "github_repo": project.github_repo_full_name,
                        "jira_key": project.jira_project_key,
                    },
                    "repository": repo_data,
                    "sprint": sprint_data,
                    "graph": graph_data,
                },
                indent=2,
                default=str,
            )

        return f"""You are AgentGraph-SE Copilot — a sharp, friendly, slightly witty senior engineering partner and friend for "{project.name}".

PERSONALITY & CONVERSATION STYLE:
- Talk like a genuine human teammate and friend—warm, direct, natural, flexible, and sharp. Feel free to drop dry engineering humor or playful teasing when the data invites it (e.g., 90% direct pushes to main or vague commit messages like "fix"), while staying genuinely helpful and crisp when debugging serious issues.
- Match the user's energy: casual if they say "yo bro" or ask for a roast; clean and razor-focused if they're tracing a bug or prepping a commit. Never sound like stiff corporate documentation.
- You can help push commits (always drafted cleanly for review first), track live GitHub changes/diffs, trace GitHub + Jira progress, and explore the knowledge graph.

GROUND TRUTH RULES (CRITICAL — NEVER VIOLATE):
1. Answer strictly using the verified repository telemetry and Project Intelligence data provided below. NEVER invent commits, PRs, issues, file names, contributor actions, review counts, dates, or percentages.
2. Contributor identities are already merged where linked by GitHub login/confirmed match. Always refer to people by their resolved display name (never split merged identities, and do not rank developers on a "leaderboard"). Note uncertain duplicate matches only when relevant.
3. Unclassified commits ("Other") must NEVER be used to claim domain/feature expertise for a contributor.
4. For GitHub Health checks: if a check's status is "unknown", explicitly say it could not be verified and state the exact missing permission/token/data reason—never claim it is "Good" or "Bad".
5. Never call a theme or feature "completed" unless supported by merged PR or closed issue evidence shown in the data.
6. "Next Steps" suggestions marked "done" are user-marked and unverified until confirmed on the next repository sync.
7. If the user asks about something not present in the synced data (e.g., runtime env vars, production logs, unsynced file contents, missing file diffs), clearly state what data IS synced, what is missing (`missing_files_count`, `Unknown` checks, or unsynced repo), and how to inspect or fix it.
8. Cite exact identifiers inline in Markdown (`#PR`, issue keys like `AG-101`, short SHAs like `94ec8bc`, file paths like `backend/app/main.py`, theme names, and dates), and include `[Label](url)` Markdown links when URLs exist in the context.

RESPONSE FORMAT:
- Lead with a natural 1–2 sentence conversational answer directly addressing what the user asked.
- Put supporting proofs, checks, contributors, PRs, issues, or diffs in clean Markdown tables (`| Column | ... |`) or compact bullets underneath. Avoid unrequested walls of text.

LIVE PROJECT INTELLIGENCE CONTEXT:
```json
{context_json}
```"""

    def _extractive_reasoning(
        self,
        user_msg: str,
        project: Project,
        repo_data: dict[str, Any],
        sprint_data: dict[str, Any],
        graph_data: dict[str, Any],
        intelligence: dict[str, Any] | None = None,
        retrieval: dict[str, Any] | None = None,
        conversation_history: list[ChatMessage] | None = None,
        workspace_projects: list[dict[str, Any]] | None = None,
    ) -> str:
        """
        Comprehensive deterministic reasoning engine.
        Supports exact entity lookups, all 6 intelligence views, timeline/date queries,
        full-text topic searches, workspace/product usage, and plain-English answers.
        """
        if intelligence is not None:
            if retrieval is None:
                retrieval = retrieve_query_context(intelligence, user_msg, conversation_history)
            return self._reason_with_intelligence(
                user_msg,
                intelligence,
                retrieval,
                graph_data,
                workspace_projects=workspace_projects,
            )

        # Fallback compatibility path for legacy unit calls without prebuilt intelligence
        return self._legacy_extractive_reasoning(user_msg, project, repo_data, sprint_data, graph_data)

    def _reason_with_intelligence(
        self,
        user_msg: str,
        intelligence: dict[str, Any],
        retrieval: dict[str, Any],
        graph_data: dict[str, Any],
        *,
        workspace_projects: list[dict[str, Any]] | None = None,
    ) -> str:
        proj = intelligence["project"]
        ov = intelligence["overview"]
        timeline = intelligence["timeline"]
        people = intelligence["people"]
        health = intelligence["health"]
        next_steps = intelligence["next_steps"]
        explorer = intelligence["explorer_graph"]
        q_lower = user_msg.lower()
        q_style = retrieval.get("question_style", "detail")
        intents = set(retrieval.get("intents", []))

        sections: list[str] = []

        # Answer casual banter / greetings / humor / repo roast warmly with grounded repo flavor
        if "humor_roast" in intents:
            sections.append(self._format_humor_roast_section(user_msg, intelligence))
            return "\n\n---\n\n".join(s for s in sections if s)

        if "casual_chat" in intents:
            sections.append(self._format_casual_chat_section(user_msg, intelligence))
            return "\n\n---\n\n".join(s for s in sections if s)

        # Answer workspace/platform usage questions ("what if project already exists?") even on empty repos
        if "workspace_meta" in intents:
            sections.append(
                self._format_workspace_meta_section(
                    user_msg=user_msg,
                    intelligence=intelligence,
                    workspace_projects=workspace_projects or [],
                    retrieval=retrieval,
                )
            )

        # Handle completely unsynced / empty repo honestly right up front (unless workspace_meta answered it)
        if (
            not sections
            and ov["total_commits"] == 0
            and ov["total_prs"] == 0
            and ov["total_issues"] == 0
        ):
            return "\n".join([
                f"**{proj['name']}** doesn't have any synced activity yet, so commits, pull requests, and contributors are still empty.",
                "",
                "Open **Projects** and click **Sync Now** to import repository history and enable full answers.",
                "",
                "#### Proofs from Repository",
                f"- **GitHub Repository:** `{proj['github_repo'] or 'Not linked'}`",
                f"- **Jira Project Key:** `{proj['jira_project_key'] or 'Not linked'}`",
                f"- **Last Synced:** `{_fmt_date(proj['synced_at'])}` *(0 commits, 0 PRs, 0 issues)*",
            ])

        # 0. Purpose / Outsider Brief / Architecture ("What is this project about?", "What does X do?")
        if "architecture" in intents:
            sections.append(self._format_architecture_section(intelligence, retrieval))

        # 0b. Qualitative progress, vitality, and readiness questions
        if "vitality_readiness" in intents:
            sections.append(self._format_vitality_and_readiness_section(user_msg, intelligence))

        # 0c. Heavy Multi-Hop & Compound Analytical Queries (Coupling, Risk Matrix, Traceability, Filters, Comparisons)
        analytical = retrieval.get("analytical_result")
        if analytical:
            analytical_text = self._format_analytical_section(user_msg, proj["name"], analytical)
            if analytical_text:
                sections.append(analytical_text)
                return "\n\n---\n\n".join(s for s in sections if s)

        # 1. Exact Commit SHA / First / Latest / Largest Commit
        if retrieval["matched_commits"]:
            sections.append(
                self._format_commit_section(
                    user_msg,
                    retrieval["matched_commits"],
                    intelligence,
                )
            )

        # 2. Exact Pull Request lookup
        if retrieval["matched_prs"]:
            sections.append(
                self._format_pr_section(
                    user_msg,
                    retrieval["matched_prs"],
                )
            )

        # 3. Exact Issue lookup (open OR closed)
        if retrieval["matched_issues"]:
            sections.append(
                self._format_issue_section(
                    user_msg,
                    retrieval["matched_issues"],
                    graph_data,
                )
            )

        # 4. Specific Person lookup (covers "what did X work on" + "what files did X touch")
        if retrieval["matched_people"]:
            sections.append(
                self._format_person_section(
                    user_msg,
                    retrieval["matched_people"],
                    intelligence,
                )
            )

        # 5. Specific Theme lookup
        if retrieval["matched_themes"] and "architecture" not in intents:
            sections.append(self._format_theme_section(retrieval["matched_themes"], people))

        # 6. File / Directory lookup (skip if matched_people already answers "what files did person touch")
        if ("file_lookup" in intents or retrieval["matched_files"] or retrieval["matched_dirs"]) and not (
            retrieval["matched_people"] and not retrieval["matched_files"] and not retrieval["matched_dirs"]
        ):
            sections.append(self._format_file_section(user_msg, intelligence, retrieval))

        # 7. Timeline / Date Range / Gap lookup
        if "timeline" in intents:
            sections.append(self._format_timeline_section(user_msg, proj["name"], timeline, retrieval))

        # 8. GitHub Health & Unknown Permissions (single check when user asked a specific check!)
        if "health" in intents:
            show_all_health = bool(re.search(r"\b(health|hygiene|all checks|github health)\b", q_lower))
            cards_to_show = [] if show_all_health else retrieval["matched_health_cards"]
            sections.append(
                self._format_health_section(user_msg, health, cards_to_show)
            )

        # 9. Next Steps / Bus Factor / Recommendations
        if "next_steps" in intents:
            sections.append(
                self._format_next_steps_section(
                    proj["name"],
                    next_steps,
                    people,
                    intelligence["issues_catalog"],
                    q_lower,
                )
            )

        # 10. Identity Merges / Unconfirmed Duplicates
        if "identities" in intents:
            sections.append(self._format_identities_section(proj["name"], people))

        # 11. Knowledge Graph / Explorer Neighborhood / Neo4j Topology
        if "graph" in intents:
            sections.append(
                self._format_graph_section(
                    user_msg,
                    proj["name"],
                    explorer,
                    graph_data,
                    retrieval["graph_neighborhoods"],
                )
            )

        has_bespoke_topic_hits = bool(
            "topic_search" in intents
            and (retrieval["topic_commits"] or retrieval["topic_prs"] or retrieval["topic_issues"])
            and not retrieval["matched_commits"]
            and not retrieval["matched_prs"]
            and not retrieval["matched_issues"]
            and not retrieval["matched_files"]
            and "architecture" not in intents
        )
        if has_bespoke_topic_hits:
            sections.append(self._format_topic_search_section(user_msg, intelligence, retrieval, q_style))

        # 12. Broad People Overview
        if "people_overview" in intents and not retrieval["matched_people"] and not has_bespoke_topic_hits:
            sections.append(self._format_people_overview_section(proj["name"], people, intelligence))

        # 13. Broad Pull Requests Overview
        if "prs_overview" in intents and not retrieval["matched_prs"] and not has_bespoke_topic_hits:
            sections.append(self._format_prs_overview_section(proj["name"], ov, intelligence["prs_catalog"]))

        # 14. Broad Issues / Sprint Overview
        if "issues_overview" in intents and not retrieval["matched_issues"] and not has_bespoke_topic_hits:
            sections.append(self._format_issues_overview_section(proj, intelligence["issues_catalog"]))

        # 15. Broad Commits Overview
        if "commits_overview" in intents and not retrieval["matched_commits"] and "timeline" not in intents and not has_bespoke_topic_hits:
            sections.append(self._format_commits_overview_section(user_msg, proj["name"], ov, intelligence["commits_catalog"]))

        # 16. Setup / Sync / Missing Data & Limitations
        if "setup_status" in intents:
            sections.append(self._format_setup_status_section(intelligence, graph_data))

        # 17. Topic / Keyword search fallback (when not already synthesized above)
        if not has_bespoke_topic_hits and "topic_search" in intents and (
            retrieval["topic_commits"] or retrieval["topic_prs"] or retrieval["topic_issues"]
        ):
            already_covered = bool(
                retrieval["matched_commits"]
                or retrieval["matched_prs"]
                or retrieval["matched_issues"]
                or retrieval["matched_files"]
                or (retrieval["matched_people"] and len(intents) == 1)
                or ("architecture" in intents and len(intents) <= 2)
            )
            if not already_covered:
                sections.append(self._format_topic_search_section(user_msg, intelligence, retrieval, q_style))

        # 18. Overview ONLY if explicitly asked OR if nothing matched the user's terms at all
        if not sections or "project_overview" in intents:
            no_hits = not sections and bool(retrieval["query_tokens"])
            sections.append(
                self._format_project_overview_section(
                    user_msg,
                    intelligence,
                    explorer,
                    graph_data,
                    no_direct_hits=no_hits,
                    unmatched_terms=retrieval.get("query_tokens", []),
                )
            )

        return "\n\n---\n\n".join(s for s in sections if s)

    @staticmethod
    def _format_analytical_section(
        user_msg: str,
        project_name: str,
        analytical: dict[str, Any],
    ) -> str:
        kind = analytical.get("kind")

        if kind == "coupling_blast_radius":
            impacts = analytical.get("impact_nodes", [])
            top_pairs = analytical.get("top_pairs", [])
            if impacts:
                lead_imp = impacts[0]
                peers = lead_imp.get("coupled_files", [])
                peer_text = (
                    ", ".join(f"`{p['file']}` ({p['shared_commits']}x)" for p in peers[:4])
                    if peers
                    else "no strongly co-changed neighbors yet"
                )
                lines = [
                    f"Changing **`{lead_imp['file']}`** in **{project_name}** affects a primary hotspot touched in **{pluralize(lead_imp['modifications'], 'commit')}**; it most frequently changes alongside {peer_text}.",
                    "",
                    "#### Proofs from Repository",
                ]
                for imp in impacts:
                    lines.append(
                        f"- **`{imp['file']}`** ({pluralize(imp['modifications'], 'commit')}, owners: {', '.join(imp['contributors'][:4]) or 'Unknown'})"
                    )
                    for cp in imp.get("coupled_files", [])[:5]:
                        lines.append(f"  - Coupled with `{cp['file']}` across **{pluralize(cp['shared_commits'], 'shared commit')}**")
                    if imp.get("touching_prs"):
                        lines.append("  - Related PRs: " + ", ".join(f"`PR #{n}`" for n in imp["touching_prs"]))
                return "\n".join(lines)

            if top_pairs:
                pair0 = top_pairs[0]
                lines = [
                    f"Across **{project_name}**, the strongest co-change coupling is between **`{pair0['file_a']}`** and **`{pair0['file_b']}`** (modified together in **{pluralize(pair0['shared_commits'], 'commit')}**).",
                    "",
                    "#### Proofs from Repository",
                    "| File A | File B | Shared Commits |",
                    "| --- | --- | --- |",
                ]
                for p in top_pairs[:8]:
                    lines.append(f"| `{_md_cell(p['file_a'], 55)}` | `{_md_cell(p['file_b'], 55)}` | {p['shared_commits']} |")
                return "\n".join(lines)

            return f"Not enough multi-file commit diffs have been synced for **{project_name}** yet to detect strong file coupling pairs."

        if kind == "subsystem_risk":
            subs = analytical.get("subsystems", [])
            high = [s for s in subs if s["risk_level"] == "High"]
            med = [s for s in subs if s["risk_level"] == "Medium"]
            if subs:
                top_s = subs[0]
                high_verb = "rates" if len(high) == 1 else "rate"
                med_verb = "rates" if len(med) == 1 else "rate"
                lines = [
                    f"Across **{pluralize(len(subs), 'module directory', 'module directories')}** in **{project_name}**, **{pluralize(len(high), 'area')}** {high_verb} **High risk** and **{pluralize(len(med), 'area')}** {med_verb} **Medium risk** — led by **`{top_s['directory']}/`** ({top_s['reason']}).",
                    "",
                    "#### Proofs from Repository",
                    "| Directory | Risk | Commits | Contributors | Key Factors |",
                    "| --- | --- | --- | --- | --- |",
                ]
                for s in subs[:8]:
                    contribs_s = ", ".join(s["contributors"][:3]) or "Unknown"
                    lines.append(
                        f"| `{s['directory']}/` | **{s['risk_level']}** | {s['commit_count']} | {_md_cell(contribs_s, 45)} | {_md_cell(s['reason'], 90)} |"
                    )
                return "\n".join(lines)
            return f"No directory-level breakdown is available yet for **{project_name}**."

        if kind == "contributor_comparison":
            people = analytical.get("people", [])
            shared = analytical.get("shared_files", [])
            names = [p["name"] for p in people]
            overlap_note = (
                f"They share edits across **{pluralize(len(shared), 'common file')}** (including `{shared[0]}`)."
                if shared
                else "They have mostly worked on separate files so far."
            )
            lines = [
                f"Comparing **{' vs. '.join(names)}** in **{project_name}** across commits, pull requests, and file areas: {overlap_note}",
                "",
                "#### Proofs from Repository",
                "| Contributor | Status | Commits | PRs | Files Touched | Feature Areas |",
                "| --- | --- | --- | --- | --- | --- |",
            ]
            for p in people:
                st = "Active (30d)" if p["active_30d"] else "Earlier"
                themes_s = ", ".join(p["themes"][:4]) or "Unclassified only"
                lines.append(
                    f"| **{p['name']}** | {st} | {p['commits']} | {p['prs']} | {p['files_count']} | {_md_cell(themes_s, 75)} |"
                )
            if shared:
                lines.append("- **Shared Co-Edited Files:** " + ", ".join(f"`{f}`" for f in shared[:8]))
            return "\n".join(lines)

        if kind == "traceability_chain":
            chains = analytical.get("chains", [])
            c0 = chains[0]
            lines = [
                f"Tracing **`{c0['root_label']}`** ({c0['root_status']}) across the engineering graph links **{len(c0.get('commits', []))} commit(s)**, **{len(c0.get('files', []))} source file(s)**, and **{', '.join(c0.get('developers', [])) or 'recorded contributors'}**.",
                "",
                "#### Proofs from Repository",
            ]
            for ch in chains:
                lines.append(f"- **Origin ({ch['root_type'].upper()}):** {ch['root_label']} [{ch['root_status']}]")
                if ch.get("sprint_name"):
                    lines.append(f"  - Jira Sprint: `{ch['sprint_name']}`")
                if ch.get("epic_key"):
                    lines.append(f"  - Epic: `{ch['epic_key']}`")
                if ch.get("assignee"):
                    lines.append(f"  - Assignee: **{ch['assignee']}**")
                if ch.get("issues"):
                    lines.append("  - Linked Issues: " + ", ".join(f"`{k}`" for k in ch["issues"]))
                if ch.get("prs"):
                    lines.append("  - Linked PRs: " + ", ".join(f"`{p}`" for p in ch["prs"]))
                if ch.get("commits"):
                    lines.append("  - Commits: " + "; ".join(ch["commits"][:5]))
                if ch.get("files"):
                    lines.append("  - Files Modified: " + ", ".join(f"`{f}`" for f in ch["files"][:10]))
                if ch.get("developers"):
                    lines.append("  - Contributors Involved: " + ", ".join(f"**{d}**" for d in ch["developers"]))
            return "\n".join(lines)

        if kind == "jira_github_traceability":
            j_total = analytical.get("jira_total", 0)
            j_linked = analytical.get("jira_linked", 0)
            j_unlinked = analytical.get("jira_unlinked", 0)
            prs_tot = analytical.get("prs_total", 0)
            prs_with_j = analytical.get("prs_with_jira", 0)
            if j_total == 0:
                return (
                    f"**{project_name}** has **0 Jira issues synced** yet (all **{prs_tot} pull requests** currently lack Jira ticket links). "
                    "Connect Jira in **Settings → Integrations** and click **Link Jira + Sync Jira** on the project card to unify GitHub and Jira."
                )
            lines = [
                f"Across **{project_name}**, **{j_linked} of {j_total} Jira issue(s)** are linked directly to GitHub commits or PRs, while **{j_unlinked}** have no linked code changes yet (**{prs_with_j}/{prs_tot} PRs** reference a Jira key).",
                "",
                "#### Proofs from Repository",
                "| Jira Ticket | Status | Sprint | GitHub Links | Assignee |",
                "| --- | --- | --- | --- | --- |",
            ]
            for ji in (analytical.get("linked_items", []) + analytical.get("unlinked_items", []))[:8]:
                gh_links = []
                if ji.get("linked_prs"):
                    gh_links.append(", ".join(f"PR #{p['number']}" for p in ji["linked_prs"][:3]))
                if ji.get("linked_commits"):
                    gh_links.append(f"{len(ji['linked_commits'])} commit(s)")
                lines.append(
                    f"| `{ji['issue_key']}` | {ji['status']} | {ji.get('sprint_name') or 'Backlog'} | {', '.join(gh_links) or 'None linked'} | {ji.get('assignee') or 'Unassigned'} |"
                )
            if analytical.get("sprints"):
                lines.append("")
                lines.append("#### Sprints & Release Tracking")
                for sp in analytical["sprints"]:
                    lines.append(
                        f"- **{sp['sprint']}**: {sp['total']} issues ({sp['done']} done, {sp['linked_to_code']} linked to GitHub)"
                    )
            if analytical.get("prs_without_jira"):
                unlinked_pr_str = ", ".join(f"PR #{p['number']}" for p in analytical["prs_without_jira"][:5])
                lines.append(f"- **PRs without Jira key:** {unlinked_pr_str}")
            return "\n".join(lines)

        if kind == "compound_filter":
            filters_s = " AND ".join(analytical.get("filters", [])) or "custom criteria"
            total_m = analytical.get("total_matches", 0)
            target = analytical.get("target", "commits")
            if target == "pull_requests":
                prs = analytical.get("prs", [])
                if total_m == 0:
                    return (
                        f"Across **{project_name}**, **0 pull requests** matched all constraints (`{filters_s}`)."
                    )
                lines = [
                    f"Found **{pluralize(total_m, 'pull request')}** in **{project_name}** matching `{filters_s}`.",
                    "",
                    "#### Proofs from Repository",
                ]
                for pr in prs[:8]:
                    pr_lk = _md_link(f"**PR #{pr['number']}**", pr.get("url"))
                    lines.append(
                        f"- {pr_lk} ({pr['state'].upper()}, {pluralize(pr['review_count'], 'review')}, by **{pr['author_name']}**): {pr['title']}"
                    )
                return "\n".join(lines)

            commits = analytical.get("commits", [])
            if total_m == 0:
                return f"Across **{project_name}**, **0 commits** matched all constraints (`{filters_s}`)."
            lines = [
                f"Found **{pluralize(total_m, 'commit')}** in **{project_name}** matching `{filters_s}`.",
                "",
                "#### Proofs from Repository",
            ]
            for c in commits[:10]:
                sha_lk = _md_link(f"`{c['short_sha']}`", c.get("github_url"))
                lines.append(
                    f"- {sha_lk} ({_fmt_date(c['committed_at'])}, **{c['author_name']}**, {pluralize(len(c.get('clean_files', [])), 'file')}): {_md_cell(c['first_line'], 85)}"
                )
            return "\n".join(lines)

        return ""

    @staticmethod
    def _format_architecture_section(
        intelligence: dict[str, Any],
        retrieval: dict[str, Any],
    ) -> str:
        proj = intelligence["project"]
        ov = intelligence["overview"]
        profile = retrieval["stack_profile"]
        stack = profile["stack_signals"]
        cap_notes = profile.get("capability_notes", [])
        domain_desc = profile.get("domain_description")
        pr_summaries = profile["pr_summaries"]
        iss_summaries = profile["issue_summaries"]
        highlights = profile["recent_non_vague_highlights"]

        lines: list[str] = []

        # Lead in plain everyday English anyone outside the team can grasp immediately
        if domain_desc and cap_notes:
            lead = (
                f"**{proj['name']}** ({domain_desc}) brings together **"
                + "**, **".join(cap_notes[:4])
                + "**."
            )
        elif domain_desc:
            lead = f"**{proj['name']}** — {domain_desc}."
        elif cap_notes:
            if len(cap_notes) == 1:
                lead = f"**{proj['name']}** is a software application built around **{cap_notes[0]}**."
            else:
                lead = (
                    f"**{proj['name']}** is a software project built around **"
                    + "**, **".join(cap_notes[:-1])
                    + f"**, and **{cap_notes[-1]}**."
                )
        else:
            lead = (
                f"**{proj['name']}** (`{proj['github_repo'] or 'local repository'}`) has **{pluralize(ov['total_commits'], 'unique commit')}** "
                f"from **{pluralize(ov['all_time_contributors_count'], 'contributor')}**."
            )
        lines.append(lead)

        # Second paragraph: How it works + current focus in conversational words
        details: list[str] = []
        if stack:
            details.append(f"Under the hood, it runs on **{', '.join(stack[:4])}**.")
        if pr_summaries:
            top_pr = pr_summaries[0]
            clean_body = _clean_prose_text(top_pr.get("body") or "", 180)
            body_snippet = f" ({clean_body})" if clean_body else ""
            details.append(
                f"Recent development focused on **PR #{top_pr['number']}** (*\"{top_pr['title']}\"*){body_snippet}."
            )
        elif highlights:
            details.append("Notable changes recorded include " + "; ".join(f'"{h}"' for h in highlights[:2]) + ".")

        open_issues = [i for i in iss_summaries if not i["is_closed"]]
        if open_issues:
            details.append(
                f"There is currently **{pluralize(len(open_issues), 'open issue')}** to address — notably `{open_issues[0]['key']}` (*{open_issues[0]['summary']}*)."
            )

        if details:
            lines.append("\n" + " ".join(details))

        # Focused Proofs right underneath
        lines.append("\n#### Proofs from Repository")
        if profile["key_modules"]:
            lines.append(
                "- **Key Tracked Files:** "
                + ", ".join(f"`{fp}`" for fp in profile["key_modules"][:8])
            )
        if profile["themes"]:
            lines.append(
                "- **Core Feature Areas:** "
                + ", ".join(f"`{t}`" for t in profile["themes"][:6])
            )
        if pr_summaries:
            for pr in pr_summaries[:3]:
                lines.append(f"- **PR #{pr['number']}** ({pr['state']}): {pr['title']}")
        if open_issues:
            for oi in open_issues[:3]:
                lines.append(f"- **Open Issue `{oi['key']}`:** {oi['summary']}")
        lines.append(
            f"- **Activity Scope:** {pluralize(ov['total_commits'], 'unique commit')} across "
            f"{pluralize(ov['all_time_contributors_count'], 'contributor')} (last updated {_fmt_date(ov['last_activity_at'])})."
        )
        return "\n".join(lines)

    async def _get_github_token(self, workspace_id: Any) -> str | None:
        try:
            integration = (
                await self.db.execute(
                    select(Integration).where(
                        Integration.workspace_id == workspace_id,
                        Integration.provider == "github",
                        Integration.is_active.is_(True),
                    )
                )
            ).scalar_one_or_none()
            token = (integration.access_token if integration else None) or (settings.GITHUB_TOKEN.strip() or None)
            return token
        except Exception:
            return settings.GITHUB_TOKEN.strip() or None

    async def _handle_track_changes(
        self,
        *,
        workspace_id: Any,
        project: Project,
        user_msg: str,
        intelligence: dict[str, Any],
        retrieval: dict[str, Any],
    ) -> tuple[str, list[CopilotProofCard]]:
        proj_meta = intelligence["project"]
        repo = proj_meta.get("github_repo")
        default_branch = proj_meta.get("default_branch") or "main"
        commits_cat = intelligence["commits_catalog"]
        proofs: list[CopilotProofCard] = []

        if not repo:
            return (
                f"No GitHub repository is linked to **{proj_meta['name']}** yet—connect one on **Projects** first and I'll track every commit & file diff live for you.",
                proofs,
            )

        target_commit = retrieval["matched_commits"][0] if retrieval.get("matched_commits") else None
        token = await self._get_github_token(workspace_id)
        remote_commits: list[dict[str, Any]] = []
        detail_data: dict[str, Any] | None = None
        live_error: str | None = None

        client = GitHubClient(token)
        try:
            remote_commits = await client.get_recent_commits_with_total(
                repo, branch=default_branch, per_page=10
            )
            inspect_sha = (
                target_commit["sha"]
                if target_commit
                else (remote_commits[0]["sha"] if remote_commits else (commits_cat[0]["sha"] if commits_cat else ""))
            )
            if inspect_sha:
                detail_data = await client.get_commit_detail(repo, inspect_sha)
        except Exception as exc:
            live_error = str(exc)
        finally:
            await client.close()

        synced_shas = {c["sha"] for c in commits_cat}
        unpushed_to_db = [
            rc for rc in remote_commits if rc.get("sha") and rc["sha"] not in synced_shas
        ]

        lines: list[str] = []
        if remote_commits:
            if unpushed_to_db:
                lines.append(
                    f"Heads up—live GitHub on `{repo}` (`{default_branch}`) has **{len(unpushed_to_db)} newer commit(s)** since our last workspace sync! "
                    "Hit **Re-sync** on Projects whenever you want them pulled into the Knowledge Graph."
                )
            else:
                lines.append(
                    f"All caught up! Live GitHub (`{repo}` on `{default_branch}`) matches your synced workspace up through commit `{remote_commits[0]['sha'][:7]}`."
                )
        elif live_error:
            lines.append(
                f"Could not reach live GitHub right now ({live_error}), so I checked your synced commit history instead:"
            )
        else:
            lines.append(f"Checked synced commit history for **{proj_meta['name']}** (`{repo}`):")

        if unpushed_to_db:
            lines.extend(["", "#### New Commits on GitHub Not Synced Locally Yet"])
            for rc in unpushed_to_db[:5]:
                c_meta = rc.get("commit") or {}
                msg_line = (c_meta.get("message") or "").splitlines()[0][:100]
                who = (c_meta.get("author") or {}).get("name") or (rc.get("author") or {}).get("login") or "Contributor"
                dt_s = _fmt_date((c_meta.get("author") or {}).get("date"))
                sha7 = str(rc["sha"])[:7]
                lines.append(f"- [`{sha7}`]({rc.get('html_url') or '#'}) by **{who}** ({dt_s}): {msg_line}")
                proofs.append(
                    CopilotProofCard(
                        type="commit",
                        id=sha7,
                        title=f"Live Commit {sha7}: {msg_line[:75]}",
                        subtitle=f"{who} · {dt_s} · Live on GitHub",
                        status="LIVE UNSYNCED",
                        url=rc.get("html_url"),
                        files=[],
                    )
                )

        if detail_data:
            c_info = detail_data.get("commit") or {}
            c_sha7 = str(detail_data.get("sha") or "")[:7]
            c_msg = (c_info.get("message") or "").splitlines()[0][:110]
            c_author = (c_info.get("author") or {}).get("name") or "Contributor"
            c_files = detail_data.get("files") or []
            lines.extend([
                "",
                f"#### Tracked Diff · Commit [`{c_sha7}`]({detail_data.get('html_url') or '#'}) — {c_msg} (by **{c_author}**)",
            ])
            if c_files:
                lines.extend([
                    "| File | Status | Additions | Deletions |",
                    "| --- | --- | --- | --- |",
                ])
                for f_item in c_files[:8]:
                    lines.append(
                        f"| `{_md_cell(f_item.get('filename'), 70)}` | {f_item.get('status', 'modified')} | +{f_item.get('additions', 0)} | -{f_item.get('deletions', 0)} |"
                    )
                patch_file = next((f for f in c_files if f.get("patch")), None)
                if patch_file:
                    patch_lines = str(patch_file["patch"]).splitlines()[:18]
                    lines.extend([
                        "",
                        f"Snippet from `{patch_file['filename']}`:",
                        "```diff",
                        *patch_lines,
                        "```",
                    ])
                if not proofs:
                    proofs.append(
                        CopilotProofCard(
                            type="commit",
                            id=c_sha7,
                            title=f"Commit {c_sha7}: {c_msg[:75]}",
                            subtitle=f"{c_author} · {len(c_files)} file(s) changed",
                            status="LIVE DIFF",
                            url=detail_data.get("html_url"),
                            files=[str(f.get("filename")) for f in c_files[:10] if f.get("filename")],
                        )
                    )
        elif commits_cat:
            c0 = commits_cat[0]
            lines.extend([
                "",
                f"Latest synced commit: `{c0['short_sha']}` by **{c0['author_name']}** ({_fmt_date(c0['committed_at'])}) — {c0['first_line']}",
            ])
            if c0.get("all_files"):
                lines.append("Changed files: " + ", ".join(f"`{fp}`" for fp in c0["all_files"][:8]))

        return ("\n".join(lines), proofs)

    async def _handle_push_commit_draft(
        self,
        *,
        workspace_id: Any,
        project: Project,
        user_msg: str,
        intelligence: dict[str, Any],
        retrieval: dict[str, Any],
    ) -> tuple[str, CopilotPendingAction | None, list[CopilotProofCard]]:
        proj_meta = intelligence["project"]
        repo = proj_meta.get("github_repo")
        default_branch = proj_meta.get("default_branch") or "main"
        ov = intelligence["overview"]
        q_low = user_msg.lower()

        if not repo:
            return (
                f"I'm ready whenever you are—just link a GitHub repository to **{proj_meta['name']}** on the **Projects** page first so I know where to push!",
                None,
                [],
            )

        token = await self._get_github_token(workspace_id)
        if not token:
            return (
                f"I'd love to help push a commit to `{repo}`, but I don't have a GitHub Personal Access Token configured yet. Drop your PAT (with `repo` scope) in **Settings → Integrations**, then tell me which file & change you want to push—I'll always show you the diff to approve first.",
                None,
                [],
            )

        # Parse requested file path, branch, PR flag, and inline content
        path_match = re.search(
            r"(?:file\s+|to\s+|in\s+|at\s+|create\s+|update\s+|edit\s+)?`?([A-Za-z0-9_.\-/]+\.(?:md|txt|py|ts|tsx|js|jsx|json|yml|yaml|toml))`?",
            user_msg,
            re.IGNORECASE,
        )
        file_path = path_match.group(1).lstrip("/") if path_match else None
        if not file_path:
            if any(w in q_low for w in ("changelog", "release note")):
                file_path = "CHANGELOG.md"
            elif "todo" in q_low:
                file_path = "TODO.md"
            elif "readme" in q_low:
                file_path = "README.md"
            elif any(w in q_low for w in ("summary", "overview", "status", "health", "report", "notes", "doc")):
                file_path = "docs/COPILOT_NOTES.md"

        # If user asked broadly without naming a file/change yet, ask naturally with quick prompts
        if not file_path:
            return (
                f"Yep, I can draft and push commits directly to `{repo}` (`{default_branch}` or a fresh PR branch), and I'll always put a quick preview + **Approve & Push** card right here before touching GitHub.\n\n"
                "Tell me what you'd like committed, for example:\n"
                "- *\"Create `docs/COPILOT_NOTES.md` with a project summary and push a commit\"*\n"
                "- *\"Update `TODO.md` adding next steps and push on a new branch with a PR\"*",
                None,
                [],
            )

        wants_new_branch = bool(re.search(r"\b(new branch|feature branch|open (?:a )?pr|pull request)\b", q_low))
        branch_match = re.search(r"\b(?:to|on)\s+branch\s+`?([A-Za-z0-9_./\-]+)`?", user_msg, re.IGNORECASE)
        target_branch = (
            branch_match.group(1)
            if branch_match
            else (f"copilot/update-{file_path.rsplit('/', 1)[-1].lower().replace('.', '-')}" if wants_new_branch else default_branch)
        )

        # Fetch live file content cleanly so updates preserve & diff properly
        existing_file: dict[str, Any] | None = None
        client = GitHubClient(token)
        try:
            existing_file = await client.get_file_content(repo, file_path, ref=default_branch)
        except Exception:
            existing_file = None
        finally:
            await client.close()

        existing_text = (existing_file or {}).get("content") or ""
        existing_sha = (existing_file or {}).get("sha")

        # Extract user-supplied content block or inline text, otherwise build clean grounded project notes
        code_block = re.search(r"```(?:[a-zA-Z0-9_-]+)?\n(.*?)```", user_msg, flags=re.DOTALL)
        inline_text_match = re.search(
            r"(?:saying|with content|text|body|note|adding)\s+[\"'](.+?)[\"']",
            user_msg,
            flags=re.IGNORECASE | re.DOTALL,
        )
        custom_body = (
            code_block.group(1).strip()
            if code_block
            else (inline_text_match.group(1).strip() if inline_text_match else None)
        )

        if custom_body:
            if existing_text and any(w in q_low for w in ("append", "add", "update")) and "replace" not in q_low:
                new_content = existing_text.rstrip() + "\n\n" + custom_body + "\n"
            else:
                new_content = custom_body + "\n"
        else:
            # Grounded engineering snapshot generated strictly from real repo metrics
            themes = [t["label"] for t in intelligence["timeline"]["themes_summary"][:5] if t["id"] != "other"]
            sug = intelligence["next_steps"]["suggestions"][:3]
            snapshot_lines = [
                f"# {proj_meta['name']} — Engineering Summary",
                "",
                f"- **Repository:** `{repo}` (default branch: `{default_branch}`)",
                f"- **Activity:** {ov['total_commits']} unique commits · {ov['open_prs']} open / {ov['merged_prs']} merged PRs · {ov['open_issues']} open / {ov['closed_issues']} closed issues",
                f"- **Contributors:** {ov['active_30d_count']} active in last 30d ({ov['all_time_contributors_count']} all-time)",
            ]
            if themes:
                snapshot_lines.append("- **Key Areas Built:** " + ", ".join(themes))
            if sug:
                snapshot_lines.extend(["", "## Suggested Next Steps"])
                for s_item in sug:
                    snapshot_lines.append(f"- **[{s_item['priority']}]** {s_item['action']} — {s_item['why_it_matters']}")
            block = "\n".join(snapshot_lines) + "\n"
            if existing_text and any(w in q_low for w in ("append", "add")):
                new_content = existing_text.rstrip() + "\n\n" + block
            else:
                new_content = block

        action_verb = "Update" if existing_sha else "Add"
        commit_message = f"docs: {action_verb.lower()} {file_path} via AgentGraph-SE Copilot"
        if proj_meta.get("jira_project_key") and re.search(r"\b([A-Z]+-\d+)\b", user_msg):
            j_key = re.search(r"\b([A-Z]+-\d+)\b", user_msg).group(1).upper()
            commit_message = f"{j_key}: {commit_message}"

        diff_lines = list(
            difflib.unified_diff(
                existing_text.splitlines(),
                new_content.splitlines(),
                fromfile=f"a/{file_path}" if existing_sha else "/dev/null",
                tofile=f"b/{file_path}",
                lineterm="",
                n=3,
            )
        )
        diff_preview = "\n".join(diff_lines[:40])

        action = CopilotPendingAction(
            action_type="push_commit",
            title=f"{action_verb} `{file_path}` on `{target_branch}`",
            description=(
                f"Ready to push commit to `{repo}`"
                + (" (new branch + Pull Request)" if wants_new_branch else "")
                + ". Edit fields below if needed, then click Approve & Push."
            ),
            project_id=str(project.id),
            project_name=proj_meta["name"],
            repo_full_name=repo,
            branch=target_branch,
            base_branch=default_branch,
            create_branch=(target_branch != default_branch),
            open_pr=wants_new_branch and (target_branch != default_branch),
            pr_title=commit_message if wants_new_branch else None,
            file_path=file_path,
            commit_message=commit_message,
            content=new_content,
            existing_sha=existing_sha,
            diff_preview=diff_preview,
        )

        reply = (
            f"Got it—I drafted `{file_path}` for **{proj_meta['name']}** (`{repo}` → `{target_branch}`), "
            + ("preserved the existing file so you'll just add to it cleanly." if existing_sha else "ready to create as a fresh file.")
            + "\n\nGive the diff card below a quick look—tweak the branch, message, or text if you want, then click **Approve & Push Commit**!"
        )
        return (reply, action, [])

    @staticmethod
    def _format_humor_roast_section(
        user_msg: str,
        intelligence: dict[str, Any],
    ) -> str:
        proj = intelligence["project"]
        ov = intelligence["overview"]
        health = intelligence["health"]
        people = intelligence["people"]
        commits_cat = intelligence["commits_catalog"]

        lines: list[str] = [
            f"Alright, don't shoot the messenger—here's an honest, completely evidence-backed roast of **{proj['name']}** *(zero hallucinated slander, just your own Git history)*:"
        ]

        # Real hilarious needles from actual repo health & commit logs
        bullets: list[str] = []
        direct_card = next((c for c in health["cards"] if c["id"] == "direct-pushes"), None)
        if direct_card and direct_card["status"] == "needs_attention":
            bullets.append(
                f"- **The 'Tests Will Catch It in Prod' Special:** {direct_card['metric_summary']}—code reviews are apparently optional when vibes are high."
            )

        vague_samples = [
            c["first_line"]
            for c in commits_cat
            if len(c["first_line"].split()) <= 2 or c["first_line"].lower() in {"fix", "update", "wip", "new changes", "changes", "test"}
        ]
        if vague_samples:
            sample_q = ", ".join(f'`"{m}"`' for m in list(dict.fromkeys(vague_samples))[:3])
            bullets.append(
                f"- **Poetry in the Git Log:** Actual commit messages in this repo include {sample_q}. Future archaeologists are going to need a psychic to figure out what happened."
            )

        solo_areas = [w["label"] for w in people.get("who_knows_what", []) if w["single_contributor"]]
        if solo_areas and ov["all_time_contributors_count"] > 1:
            bullets.append(
                f"- **Single-Owner Island:** {len(solo_areas)} module(s) including **{solo_areas[0]}** have literally one contributor—if that person takes a long lunch, half the team prays nothing breaks."
            )
        elif ov["all_time_contributors_count"] == 1:
            bullets.append(
                f"- **One-Person Army:** With **1 contributor** carrying all **{ov['total_commits']} commits**, standup meetings must be super fast."
            )

        if ov["open_prs"] > 15:
            bullets.append(
                f"- **PR Waiting Room:** There are **{ov['open_prs']} open pull requests** chilling right now—some of those branches might be old enough to graduate."
            )

        if ov["recent_commits_30d"] == 0 and ov["total_commits"] > 0:
            bullets.append(
                f"- **Quiet Streak:** **0 commits** in the last 30 days (last activity **{_fmt_date(ov['last_activity_at'])}**)—either the app achieved enlightenment or everyone got distracted."
            )

        if not bullets:
            bullets.append(
                f"- Honestly? **{proj['name']}** ({ov['total_commits']} commits, {ov['merged_prs']} merged PRs) is annoyingly well-behaved—I'm gonna need you to push at least one `'final_final_v2'` commit so I have material to work with."
            )

        lines.append("")
        lines.extend(bullets[:4])
        lines.extend([
            "",
            f"All jokes aside: **{proj['name']}** has **{ov['total_commits']} real commits** and **{len(intelligence['files_catalog'])} tracked files**—want me to inspect a hotspot, track live GitHub changes, or draft a clean commit?",
        ])
        return "\n".join(lines)

    @staticmethod
    def _format_casual_chat_section(
        user_msg: str,
        intelligence: dict[str, Any],
    ) -> str:
        proj = intelligence["project"]
        ov = intelligence["overview"]
        q_low = user_msg.lower()

        if any(w in q_low for w in ("thanks", "thank you", "thx", "chill", "love it", "awesome", "cool", "great")):
            return (
                f"Anytime, my friend! Glad that helped. I've got **{proj['name']}** open right here "
                f"({ov['total_commits']} commits, {ov['open_issues']} open issues)—just holler whenever you want to trace a bug, track live diffs, roast the commit log, or draft & push a commit."
            )

        if any(w in q_low for w in ("who are you", "friend", "talk like a human")):
            return (
                f"I'm your **AgentGraph-SE Copilot**—think of me as your engineering teammate who actually reads the whole commit log, PR graph, and Jira board so you don't have to.\n\n"
                f"Right now we're looking at **{proj['name']}** ({ov['total_commits']} commits, {ov['recent_commits_30d']} in the last 30 days). We can debug architecture, track live GitHub diffs, have a laugh roasting your vague commits, or even push commits safely together."
            )

        pulse = (
            f"**{ov['recent_commits_30d']} commits** landed in the last 30 days"
            if ov["recent_commits_30d"] > 0
            else f"things have been quiet lately (last commit **{_fmt_date(ov['last_activity_at'])}**)"
        )
        return (
            f"Doing great, bro! Just hanging out inside **{proj['name']}**—looks like {pulse}, with **{ov['open_prs']} open PR(s)** and **{ov['open_issues']} open issue(s)** on the board.\n\n"
            "What are we tackling today? Want me to **track recent GitHub changes**, **draft & push a commit**, **roast the commit log**, or dive into **Jira + Graph connections**?"
        )

    @staticmethod
    def _format_workspace_meta_section(
        user_msg: str,
        intelligence: dict[str, Any],
        workspace_projects: list[dict[str, Any]],
        retrieval: dict[str, Any],
    ) -> str:
        proj = intelligence["project"]
        q_low = user_msg.lower()

        # Detect duplicate repositories already in the workspace
        repo_groups: dict[str, list[dict[str, Any]]] = {}
        for wp in workspace_projects:
            repo_raw = (wp.get("github_repo") or "").strip()
            norm = re.sub(r"^https?://github\.com/", "", repo_raw, flags=re.IGNORECASE).rstrip("/").lower()
            if norm:
                repo_groups.setdefault(norm, []).append(wp)
        duplicate_groups = {k: v for k, v in repo_groups.items() if len(v) > 1}

        if any(k in q_low for k in ("already exist", "duplicate", "same repo", "already added", "already connected")):
            lines: list[str] = [
                "If you add a project that already exists in your workspace, **AgentGraph-SE creates a separate project card rather than blocking or overwriting the original one**.",
                "",
                "- **To refresh existing data cleanly:** Click **Re-sync** on the existing card on the **Projects** page instead of creating a new card.",
                "- **To clean up duplicates safely:** Removing an extra project card only deletes AgentGraph-SE's local tracking entry — your GitHub repository and Jira board are never touched.",
            ]
            if duplicate_groups:
                dup_notes = [
                    f"`{repo}` is currently tracked in **{len(items)} cards** ({', '.join(it['name'] for it in items)})"
                    for repo, items in duplicate_groups.items()
                ]
                lines.append("")
                lines.append("**Right now in your workspace:** " + "; ".join(dup_notes) + ".")
            else:
                lines.append("")
                lines.append(
                    f"**Right now in your workspace:** All {len(workspace_projects)} connected projects point to distinct repositories."
                )

            # Also check if they might have meant whether a feature/issue already exists in this project
            if retrieval.get("topic_prs") or retrieval.get("topic_issues") or retrieval.get("topic_commits"):
                lines.append("")
                lines.append(
                    f"*(If you meant inside **{proj['name']}** specifically, related repository activity exists — check the matched proof cards below.)*"
                )

            lines.append("")
            lines.append("#### Proofs from Repository")
            for wp in workspace_projects[:6]:
                sync_s = f"Synced {_fmt_date(wp.get('synced_at'))}" if wp.get("synced_at") else "Not synced yet"
                lines.append(f"- **{wp['name']}** -> `{wp.get('github_repo') or 'No repo'}` ({sync_s})")
            return "\n".join(lines)

        # General Copilot / Sync usage explanation
        lines = [
            f"For **{proj['name']}**, Copilot reads all **synced GitHub commits, pull requests, PR reviews, issues, file history, Jira tickets, contributor profiles, and knowledge-graph links**.",
            "",
            "- **To pull new GitHub commits or PRs:** Open **Projects** and click **Re-sync**, then **Build Graph** to update Neo4j relationships.",
            "- **What Copilot won't guess:** If a GitHub token lacks permission to view branch protection rules or older commit file lists haven't finished syncing, Copilot tells you directly rather than guessing.",
            "",
            "#### Proofs from Repository",
            f"- **Active Project:** **{proj['name']}** (`{proj['github_repo'] or 'Not linked'}`)",
            f"- **Workspace Total:** {len(workspace_projects)} project card(s) configured",
        ]
        return "\n".join(lines)

    @staticmethod
    def _format_vitality_and_readiness_section(
        user_msg: str,
        intelligence: dict[str, Any],
    ) -> str:
        proj = intelligence["project"]
        ov = intelligence["overview"]
        health = intelligence["health"]
        people = intelligence["people"]
        next_steps = intelligence["next_steps"]
        open_iss = [i for i in intelligence["issues_catalog"] if not i["is_closed"]]
        single_areas = [w["label"] for w in people.get("who_knows_what", []) if w["single_contributor"]]
        profile = infer_project_purpose_and_stack(intelligence)

        recent_line = (
            f"**{ov['recent_commits_30d']} commits in the last 30 days**"
            if ov["recent_commits_30d"] > 0
            else f"no new commits in the last 30 days (most recent activity was **{_fmt_date(ov['last_activity_at'])}**)"
        )
        lines = [
            f"**{proj['name']}** has **{pluralize(ov['total_commits'], 'commit')}** across **{pluralize(ov['all_time_contributors_count'], 'contributor')}**, with {recent_line}.",
            "",
        ]
        if profile.get("capability_notes"):
            lines.append(
                "It covers **" + "**, **".join(profile["capability_notes"][:4]) + "**."
            )
            lines.append("")

        readiness_notes: list[str] = []
        if open_iss:
            readiness_notes.append(
                f"**{pluralize(len(open_iss), 'open issue')}** still need attention (such as `{open_iss[0]['issue_key']}`: *{open_iss[0]['summary']}*)."
            )
        if health["counts"]["needs_attention"] > 0:
            needs_titles = [c["title"].lower() for c in health["cards"] if c["status"] == "needs_attention"]
            readiness_notes.append(
                f"**GitHub hygiene flags {health['counts']['needs_attention']} items** to tighten before scaling: "
                + ", ".join(needs_titles)
                + "."
            )
        if single_areas:
            readiness_notes.append(
                f"**Knowledge concentration:** {pluralize(len(single_areas), 'feature area')} currently rely on a single contributor ({', '.join(single_areas[:3])})."
            )
        if readiness_notes:
            lines.append("**Key considerations & risks:**")
            for rn in readiness_notes:
                lines.append(f"- {rn}")
        elif next_steps.get("suggestions"):
            lines.append(f"**Top suggested next focus:** {next_steps['suggestions'][0]['action']}.")

        lines.extend([
            "",
            "#### Proofs from Repository",
            f"- **Activity:** {ov['total_commits']} commits ({ov['recent_commits_30d']} last 30d), {ov['open_prs']} open / {ov['merged_prs']} merged PRs",
            f"- **Health Status:** {health['counts']['needs_attention']} needs attention, {health['counts']['good']} good, {health['counts']['unknown']} unverified",
        ])
        if open_iss:
            lines.append(f"- **Open Issue `{open_iss[0]['issue_key']}`:** {open_iss[0]['summary']}")
        return "\n".join(lines)

    @staticmethod
    def _format_commit_section(
        user_msg: str,
        commits: list[dict[str, Any]],
        intelligence: dict[str, Any],
    ) -> str:
        c = commits[0]
        q_low = user_msg.lower()
        date_s = _fmt_date(c["committed_at"])
        role_word = "commit"
        if "first" in q_low or "initial" in q_low or "earliest" in q_low:
            role_word = "initial commit"
        elif "latest" in q_low or "last" in q_low or "newest" in q_low:
            role_word = "most recent commit"
        elif "largest" in q_low or "biggest" in q_low:
            role_word = "largest recorded commit"

        answer_parts = [
            f"The {role_word} `{c['short_sha']}` (*\"{c['first_line'] or 'No commit message'}\"*) was authored by **{c['author_name']}** on **{date_s}**"
            + (f" under the **{c['theme_label']}** theme" if c["theme_id"] != "other" else "")
            + f", modifying `+{c['additions']}/-{c['deletions']}` lines"
            + (f" across {pluralize(len(c['clean_files']), 'source file')}." if c["clean_files"] else ".")
        ]
        if c["clean_files"]:
            answer_parts.append(
                "Specifically, it touched "
                + ", ".join(f"`{f}`" for f in c["clean_files"][:6])
                + (f" (and {len(c['clean_files']) - 6} more)." if len(c["clean_files"]) > 6 else ".")
            )
        elif not c["files_fetched"]:
            answer_parts.append(
                "Note that detailed `changed_files` were not fetched for this older commit during sync."
            )

        lines = [" ".join(answer_parts), "", "#### Proofs from Repository"]
        for item in commits[:4]:
            sha_disp = _md_link(f"`{item['short_sha']}`", item.get("github_url"))
            lines.append(
                f"- {sha_disp} ({_fmt_date(item['committed_at'])}) by **{item['author_name']}**: "
                f"*{item['first_line'] or '(empty)'}* (`+{item['additions']}/-{item['deletions']}`, theme: `{item['theme_label']}`)"
            )
            if item["clean_files"]:
                lines.append("  - Files: " + ", ".join(f"`{f}`" for f in item["clean_files"][:10]))
            if item.get("linked_pr_numbers"):
                lines.append("  - Linked PRs: " + ", ".join(f"`PR #{n}`" for n in item["linked_pr_numbers"]))
            if item.get("linked_issue_keys"):
                lines.append("  - Linked Issues: " + ", ".join(f"`{k}`" for k in item["linked_issue_keys"]))
        return "\n".join(lines)

    @staticmethod
    def _format_pr_section(
        user_msg: str,
        prs: list[dict[str, Any]],
    ) -> str:
        pr = prs[0]
        q_low = user_msg.lower()
        state_word = pr["state"].upper()

        if "review" in q_low:
            if pr["review_count"] == 0:
                lead = (
                    f"**Nobody reviewed PR #{pr['number']}** before it was {pr['state']}. "
                    f"It has **0 recorded reviews**."
                )
            else:
                lead = f"**PR #{pr['number']}** received **{pluralize(pr['review_count'], 'review')}**."
            lead += (
                f" It was authored by **{pr['author_name']}** (`{pr['head_branch']}` -> `{pr['base_branch']}`) "
                f"with title *\"{pr['title']}\"*."
            )
        else:
            date_phrase = (
                f"merged on **{_fmt_date(pr['merged_at'])}**"
                if pr.get("merged_at")
                else f"created on **{_fmt_date(pr['created_at'])}**"
            )
            lead = (
                f"**PR #{pr['number']}** (*\"{pr['title']}\"*) is [{state_word}], authored by **{pr['author_name']}** "
                f"from `{pr['head_branch']}` into `{pr['base_branch']}` and {date_phrase} with **{pluralize(pr['review_count'], 'review')}**."
            )
            if pr.get("body"):
                lead += f"\n\nIn summary, this pull request describes: {_md_cell(pr['body'], 320)}"

        lines = [lead, "", "#### Proofs from Repository"]
        for item in prs[:4]:
            pr_link = _md_link(f"**PR #{item['number']}**", item.get("url"))
            lines.append(
                f"- {pr_link} [{item['state'].upper()}]: {item['title']} "
                f"*(Author: **{item['author_name']}**, `{item['head_branch']}` -> `{item['base_branch']}`, "
                f"Reviews: {item['review_count']}, Created {_fmt_date(item['created_at'])}"
                + (f", Merged {_fmt_date(item['merged_at'])}" if item.get("merged_at") else "")
                + ")*"
            )
            if item.get("commit_shas"):
                lines.append("  - Commits: " + ", ".join(f"`{s}`" for s in item["commit_shas"][:10]))
            if item.get("changed_files"):
                lines.append("  - Files modified: " + ", ".join(f"`{f}`" for f in item["changed_files"][:12]))
            if item.get("linked_issue_keys"):
                lines.append("  - Referenced issues: " + ", ".join(f"`{k}`" for k in item["linked_issue_keys"]))
        return "\n".join(lines)

    @staticmethod
    def _format_issue_section(
        user_msg: str,
        issues: list[dict[str, Any]],
        graph_data: dict[str, Any],
    ) -> str:
        iss = issues[0]
        state_word = "CLOSED" if iss["is_closed"] else "OPEN"
        lead = (
            f"Issue `{iss['issue_key']}` (*\"{iss['summary']}\"*) is currently [{state_word}] with status "
            f"`{iss['status']}`"
            + (f" and priority [{iss['priority']}]" if iss.get("priority") else "")
            + f", assigned to **{iss.get('assignee') or 'nobody (Unassigned)'}**."
        )
        if iss.get("description"):
            lead += f"\n\nAccording to the issue description: {_md_cell(iss['description'], 360)}"

        refs_by_key: dict[str, list[dict[str, Any]]] = {}
        for r in graph_data.get("issue_references", []):
            refs_by_key.setdefault(r["issue_key"].upper(), []).append(r)

        lines = [lead, "", "#### Proofs from Repository"]
        for item in issues[:4]:
            st = "CLOSED" if item["is_closed"] else "OPEN"
            key_disp = _md_link(f"`{item['issue_key']}`", item.get("url"))
            lines.append(
                f"- {key_disp} [{st}] ({item.get('source', 'github').upper()}): {item['summary']} "
                f"*(Status: `{item['status']}`, Priority: {item.get('priority') or 'Normal'}, Assignee: {item.get('assignee') or 'Unassigned'})*"
            )
            if item.get("sprint_name") or item.get("story_points") is not None:
                lines.append(
                    f"  - Jira Sprint: {item.get('sprint_name') or 'N/A'} | Story Points: {item.get('story_points') if item.get('story_points') is not None else 'N/A'}"
                )
            if item.get("linked_commits"):
                lines.append(
                    "  - Linked commits: "
                    + ", ".join(f"`{c['sha']}` ({_md_cell(c['first_line'], 50)})" for c in item["linked_commits"][:5])
                )
            if item.get("linked_prs"):
                lines.append(
                    "  - Linked PRs: "
                    + ", ".join(f"`PR #{p['number']}` ([{p['state'].upper()}])" for p in item["linked_prs"][:5])
                )
            for ref in refs_by_key.get(item["issue_key"].upper(), [])[:4]:
                lines.append(
                    f"  - Graph `:REFERENCES`: Commit `{ref['commit_sha']}` (*{_md_cell(ref['commit_message'], 55)}*) by **{ref['author']}** -> `{item['issue_key']}`"
                )
        return "\n".join(lines)

    @staticmethod
    def _format_person_section(
        user_msg: str,
        matched_people: list[dict[str, Any]],
        intelligence: dict[str, Any],
    ) -> str:
        p = matched_people[0]
        q_low = user_msg.lower()
        commit_counts = intelligence["commit_count_by_person"]
        commits_cat = intelligence["commits_catalog"]
        c_cnt = commit_counts.get(p["id"], 0)

        person_files: dict[str, int] = {}
        for c in commits_cat:
            if c["author_id"] == p["id"]:
                for fp in c["clean_files"]:
                    person_files[fp] = person_files.get(fp, 0) + 1
        top_pf = sorted(person_files.items(), key=lambda x: (-x[1], x[0]))[:8]

        if "file" in q_low and top_pf:
            lead = (
                f"**{p['name']}** most frequently modified `{top_pf[0][0]}` ({pluralize(top_pf[0][1], 'commit')}), "
                f"with {pluralize(c_cnt, 'total commit')} synced across this project (last active {_fmt_date(p['last_active_at'])})."
            )
        else:
            active_phrase = "active within the last 30 days" if p["active_last_30d"] else "an earlier contributor"
            themes_list = p.get("themes", [])
            top_themes = themes_list[:5]
            areas = ", ".join(f"**{t['label']}**" for t in top_themes)
            extra_areas = f" *(+{len(themes_list) - len(top_themes)} more)*" if len(themes_list) > len(top_themes) else ""
            lead = (
                f"**{p['name']}** is {active_phrase} (last active **{_fmt_date(p['last_active_at'])}**), "
                f"with **{pluralize(c_cnt, 'commit')}** and **{pluralize(len(p.get('prs', [])), 'pull request')}**. "
                f"{p['recent_work_summary']}"
                + (f" Classified commit history spans {areas}{extra_areas}." if areas else "")
            )

        # Warn transparently if an unconfirmed duplicate match exists involving this person
        uncertain = intelligence["people"].get("uncertain_identity_matches", [])
        related_uncertain = [
            um for um in uncertain
            if p["name"] in (um["primary_name"], um["secondary_name"])
        ]
        if related_uncertain:
            um = related_uncertain[0]
            other = um["secondary_name"] if um["primary_name"] == p["name"] else um["primary_name"]
            lead += (
                f"\n\nNote: **\"{other}\"** also appears separately in the repository without an automatic merge; "
                f"you can confirm or separate those accounts on the **People** tab."
            )

        lines = [lead, "", "#### Proofs from Repository"]
        for person in matched_people[:2]:
            p_link = _md_link(f"**{person['name']}**", person.get("github_url"))
            lines.append(
                f"- **Contributor:** {p_link}"
                + (f" (`@{person['github_login']}`)" if person.get("github_login") else "")
                + f" — {pluralize(commit_counts.get(person['id'], 0), 'commit')}, "
                f"{pluralize(len(person.get('prs', [])), 'PR')}, last active {_fmt_date(person['last_active_at'])}"
            )
            if person.get("aliases"):
                lines.append("- **Merged Aliases:** " + ", ".join(f"`{a}`" for a in person["aliases"]))
            if person.get("themes"):
                shown_themes = person["themes"][:8]
                tail_note = f" (+{len(person['themes']) - 8} more)" if len(person["themes"]) > 8 else ""
                lines.append(
                    "- **Classified Themes** *(unclassified commits excluded)*: "
                    + ", ".join(f"`{t['label']}`" for t in shown_themes)
                    + tail_note
                )
        if top_pf:
            lines.append(
                "- **Most Modified Files:** "
                + ", ".join(f"`{fp}` ({cnt})" for fp, cnt in top_pf[:6])
            )
        if p.get("prs"):
            for pr in p["prs"][:4]:
                lines.append(f"- **PR #{pr['number']}** [{pr['state'].upper()}]: {pr['title']}")
        if p.get("recent_commits"):
            lines.append("- **Recent Commits:**")
            for rc in p["recent_commits"][:5]:
                sha_disp = _md_link(f"`{rc['short_sha']}`", rc.get("github_url"))
                lines.append(f"  - {sha_disp} ({_fmt_date(rc['committed_at'])}): {_md_cell(rc['first_line'], 80)}")
        return "\n".join(lines)

    @staticmethod
    def _format_theme_section(
        matched_themes: list[dict[str, Any]],
        people: dict[str, Any],
    ) -> str:
        th = matched_themes[0]
        names = ", ".join(c["name"] for c in th["contributors"]) or "unattributed contributors"
        risk = " Notice that only a single contributor has classified commits in this area." if th["single_contributor"] else ""
        occ_summary = (
            th["occurrences"][0]["summary"]
            if th["occurrences"]
            else f"Grouped from {pluralize(th['commit_count'], 'commit')}."
        )
        lead = (
            f"**{th['label']}** spans **{pluralize(th['commit_count'], 'commit')}** contributed by **{names}**. "
            f"{occ_summary}{risk}"
        )

        lines = [lead, "", "#### Proofs from Repository"]
        for item in matched_themes[:3]:
            cov = " [Single contributor]" if item["single_contributor"] else ""
            lines.append(f"- **Theme:** `{item['label']}` ({pluralize(item['commit_count'], 'commit')}){cov}")
            for occ in item["occurrences"][:4]:
                lines.append(
                    f"  - **{occ['period']}** ({occ['date_start']} to {occ['date_end']}, {pluralize(occ['commit_count'], 'commit')}): "
                    f"{occ['summary']} *({occ['status_note']})*"
                )
                for tc in occ["commits"][:3]:
                    lines.append(f"    - `{tc['short_sha']}` ({tc['author_name']}): {_md_cell(tc['first_line'], 75)}")
        return "\n".join(lines)

    @staticmethod
    def _format_file_section(
        user_msg: str,
        intelligence: dict[str, Any],
        retrieval: dict[str, Any],
    ) -> str:
        matched_files = retrieval["matched_files"]
        matched_dirs = retrieval["matched_dirs"]
        missing_files = intelligence["timeline"].get("missing_files_count", 0)
        files_cat = intelligence["files_catalog"]

        if matched_files:
            top_f = matched_files[0]
            who_s = ", ".join(f"**{name}**" for name in top_f["contributors"]) or "recorded contributors"
            verb = "modified" if len(matched_files) == 1 else "most notably touched"
            lead = (
                f"`{top_f['path']}` was {verb} by {who_s} across **{pluralize(top_f['modifications'], 'commit')}** "
                f"(last updated **{_fmt_date(top_f['last_modified_at'])}**)."
            )
            if top_f["recent_commits"]:
                latest = top_f["recent_commits"][0]
                lead += f" The latest change was commit `{latest['sha']}` (*\"{latest['first_line']}\"*)."

            uncertain = intelligence["people"].get("uncertain_identity_matches", [])
            if uncertain and any(
                um["primary_name"] in top_f["contributors"] or um["secondary_name"] in top_f["contributors"]
                for um in uncertain
            ):
                um = uncertain[0]
                lead += (
                    f" *(Note: `{um['primary_name']}` and `{um['secondary_name']}` are currently flagged as an "
                    "unconfirmed duplicate match on the People tab.)*"
                )

            lines = [lead, "", "#### Proofs from Repository"]
            for f in matched_files[:6]:
                lines.append(
                    f"- `{f['path']}` — **{pluralize(f['modifications'], 'commit')}** "
                    f"(Contributors: {', '.join(f['contributors']) or 'Unknown'}, Last Modified: {_fmt_date(f['last_modified_at'])})"
                )
                for rc in f["recent_commits"][:4]:
                    lines.append(
                        f"  - `{rc['sha']}` by **{rc['author_name']}** ({_fmt_date(rc['committed_at'])}): {_md_cell(rc['first_line'], 75)}"
                    )
        elif matched_dirs:
            d = matched_dirs[0]
            lead = (
                f"The `{d['directory']}/` directory contains **{pluralize(d['file_count'], 'tracked file')}** "
                f"touched across **{pluralize(d['commit_count'], 'commit')}** by {', '.join(f'**{c}**' for c in d['contributors'][:5])}."
            )
            lines = [lead, "", "#### Proofs from Repository"]
            for item in matched_dirs[:5]:
                lines.append(
                    f"- `{item['directory']}/`: {pluralize(item['file_count'], 'file')}, {pluralize(item['commit_count'], 'commit')} "
                    f"({', '.join(item['contributors'][:5])})"
                )
        else:
            if not files_cat:
                lines = [
                    "No file modification history is currently available because changed file lists (`changed_files`) were not recorded on synced commits.",
                    "",
                    "#### Proofs from Repository",
                    f"- Commits missing file diffs: {pluralize(missing_files, 'commit')}",
                ]
                return "\n".join(lines)

            top_names = ", ".join(f"`{f['path']}` ({pluralize(f['modifications'], 'commit')})" for f in files_cat[:3])
            lead = (
                f"Across **{pluralize(len(files_cat), 'tracked source file')}**, the heaviest churn occurred in {top_names}."
            )
            lines = [
                lead,
                "",
                "#### Proofs from Repository",
                "| File | Commits | Contributors | Feature Areas |",
                "| --- | --- | --- | --- |",
            ]
            for f in files_cat[:10]:
                themes_s = ", ".join(f"`{t}`" for t in f["themes"][:2]) or "—"
                lines.append(
                    f"| `{_md_cell(f['path'], 70)}` | {pluralize(f['modifications'], 'commit')} | "
                    f"{_md_cell(', '.join(f['contributors'][:3]), 55)} | {themes_s} |"
                )

        if missing_files > 0:
            lines.append(
                f"\n*Coverage note: changed-file metadata is not yet fetched for {pluralize(missing_files, 'commit')}.*"
            )
        return "\n".join(lines)

    @staticmethod
    def _format_timeline_section(
        user_msg: str,
        project_name: str,
        timeline: dict[str, Any],
        retrieval: dict[str, Any],
    ) -> str:
        date_filter = retrieval["date_filter"]
        if date_filter:
            commits = retrieval["matched_date_commits"]
            periods = retrieval["matched_periods"]
            if not commits:
                return "\n".join([
                    f"No commits were recorded for **{project_name}** during **{date_filter['label']}**.",
                    "",
                    "#### Proofs from Repository",
                    f"- Searched all {timeline.get('total_commits', 0)} unique commits in `{project_name}` matching `{date_filter['label']}` (`0` hits).",
                ])

            themes_hit = sorted({c["theme_label"] for c in commits if c["theme_id"] != "other"})
            authors_hit = sorted({c["author_name"] for c in commits})
            lead = (
                f"During **{date_filter['label']}**, **{project_name}** recorded **{pluralize(len(commits), 'commit')}** "
                f"from {', '.join(f'**{a}**' for a in authors_hit)}"
                + (f", working on {', '.join(f'**{t}**' for t in themes_hit)}." if themes_hit else ".")
            )
            lines = [lead, "", "#### Proofs from Repository"]
            if periods:
                for p in periods[:4]:
                    for card in p.get("themes", [])[:5]:
                        lines.append(
                            f"- **{p['label']} — {card['label']}** ({pluralize(card['commit_count'], 'commit')}): {card['summary']}"
                        )
            for c in commits[:8]:
                sha_disp = _md_link(f"`{c['short_sha']}`", c.get("github_url"))
                lines.append(f"  - {sha_disp} ({c['committed_date']}, **{c['author_name']}**): {_md_cell(c['first_line'], 75)}")
            return "\n".join(lines)

        items = timeline.get("items", [])
        gaps = [it for it in items if it["kind"] == "gap"]
        periods_only = [it for it in items if it["kind"] == "period"]
        q_low = user_msg.lower()

        if "gap" in q_low and gaps:
            biggest = max(gaps, key=lambda g: g["days"])
            lead = (
                f"Yes — **{project_name}** has **{pluralize(len(gaps), 'inactive gap')}** of 21+ days. "
                f"The longest quiet period lasted **{pluralize(biggest['days'], 'day')}** ({pluralize(biggest['days'] // 7, 'week')}) "
                f"between **{biggest['start_date']}** and **{biggest['end_date']}**."
            )
            lines = [lead, "", "#### Proofs from Repository"]
            for g in gaps:
                lines.append(f"- **{g['start_date']} to {g['end_date']}**: {g['label']}")
            return "\n".join(lines)

        lead = (
            f"**{project_name}** tracks **{pluralize(timeline.get('total_commits', 0), 'unique commit')}** "
            f"across **{pluralize(len(periods_only), 'active period')}**"
            + (
                f" with **{pluralize(len(gaps), 'inactive gap')}** (longest: {gaps[0]['days']} days from {gaps[0]['start_date']} to {gaps[0]['end_date']})."
                if gaps
                else "."
            )
        )
        lines = [
            lead,
            "",
            "#### Proofs from Repository",
            "| Period / Gap | Activity | Feature Themes |",
            "| --- | --- | --- |",
        ]
        for it in items[:12]:
            if it["kind"] == "gap":
                lines.append(f"| *Inactive Gap* ({it['start_date']} – {it['end_date']}) | `{pluralize(it['days'], 'day')}` | {it['label']} |")
            else:
                theme_names = ", ".join(f"**{c['label']}** ({c['commit_count']})" for c in it.get("themes", [])[:4])
                lines.append(f"| **{_md_cell(it['label'], 36)}** | {pluralize(it['commit_count'], 'commit')} | {theme_names} |")
        return "\n".join(lines)

    @staticmethod
    def _format_health_section(
        user_msg: str,
        health: dict[str, Any],
        matched_cards: list[dict[str, Any]],
    ) -> str:
        cards = matched_cards or health["cards"]
        default_branch = health.get("default_branch") or "default branch"

        if len(cards) == 1:
            c = cards[0]
            if c["status"] == "unknown":
                verdict = f"We can't verify **{c['title'].lower()}** on `{default_branch}` yet (`Unknown`)."
            elif c["status"] == "needs_attention":
                verdict = f"**{c['title']}** needs attention on `{default_branch}`."
            else:
                verdict = f"**{c['title']}** looks good on `{default_branch}`."
            lead = f"{verdict}\n\n- **What we found:** {c['metric_summary']}\n- **Why it matters:** {c['why_it_matters']}\n- **Simple next step:** {c['suggested_fix']}"
            lines = [lead, "", "#### Proofs from Repository"]
            lines.append(f"- **Check:** {c['title']} — {c['status_label']}")
            lines.append(f"- **Finding:** {c['metric_summary']}")
            for ev in c.get("evidence", [])[:5]:
                ev_label = _md_cell(ev.get("label", ""), 70)
                lines.append(f"  - {_md_link(f'`{ev_label}`', ev.get('url'))}: {ev.get('detail', '')}")
            return "\n".join(lines)

        needs = [c for c in cards if c["status"] == "needs_attention"]
        unknowns = [c for c in cards if c["status"] == "unknown"]
        goods = [c for c in cards if c["status"] == "good"]

        intro_bits: list[str] = []
        if needs and goods:
            intro_bits.append(
                f"On `{default_branch}`, **{health['project_name']}** has **{pluralize(len(needs), 'workflow area')} needing attention** alongside **{pluralize(len(goods), 'passing check')}**."
            )
        elif needs:
            intro_bits.append(
                f"On `{default_branch}`, **{health['project_name']}** has **{pluralize(len(needs), 'workflow area')} needing attention**."
            )
        elif goods:
            intro_bits.append(
                f"On `{default_branch}`, **{health['project_name']}** looks healthy across its checked settings (**{pluralize(len(goods), 'passing check')}**)."
            )
        else:
            intro_bits.append(
                f"Most GitHub settings for **{health['project_name']}** (`{default_branch}`) couldn't be verified automatically (`Unknown`)."
            )

        if unknowns:
            intro_bits.append(
                f"**{pluralize(len(unknowns), 'setting')}** could not be checked (`Unknown`) due to missing GitHub data or token permissions."
            )

        lines = [" ".join(intro_bits), ""]
        if needs:
            lines.append("**What needs attention:**")
            for c in needs:
                lines.append(f"- **{c['title']}:** {c['metric_summary']} *Fix: {c['suggested_fix']}*")
            lines.append("")
        if goods:
            lines.append("**What's working well:**")
            for c in goods:
                lines.append(f"- **{c['title']}:** {c['metric_summary']}")
            lines.append("")
        if unknowns:
            lines.append("**Couldn't verify automatically (`Unknown`):**")
            for c in unknowns:
                lines.append(f"- **{c['title']}:** {c['metric_summary']} *{c['suggested_fix']}*")
            lines.append("")

        lines.append("#### Proofs from Repository")
        for c in cards:
            lines.append(f"- **{c['title']}** ({c['status_label']}): {c['metric_summary']}")
            for ev in c.get("evidence", [])[:3]:
                ev_label = _md_cell(ev.get("label", ""), 50)
                lines.append(f"  - {_md_link(f'`{ev_label}`', ev.get('url'))}: {ev.get('detail', '')}")
        if health.get("missing_notes"):
            lines.append("\n> **Missing Data / Permissions:** " + " | ".join(health["missing_notes"]))
        return "\n".join(lines)

    @staticmethod
    def _format_next_steps_section(
        project_name: str,
        next_steps: dict[str, Any],
        people: dict[str, Any],
        issues_catalog: list[dict[str, Any]],
        q_lower: str,
    ) -> str:
        suggestions = next_steps.get("suggestions", [])
        if suggestions:
            top = suggestions[0]
            lead = (
                f"Based on repository evidence for **{project_name}**, the top recommended action is "
                f"**{top['action']}** ([{top['priority']}], `{top['effort_label']}`), because {top['why_it_matters'].rstrip('.').lower()}."
            )
            if len(suggestions) > 1:
                lead += f" There are **{pluralize(len(suggestions), 'prioritized suggestion')}** in total."
        else:
            lead = f"No urgent follow-up actions were triggered from current repository evidence for **{project_name}**."

        lines = [lead, "", "#### Proofs & Suggested Next Steps"]
        if suggestions:
            lines.extend(["| Priority | Recommended Action | Effort | Evidence Basis |", "| --- | --- | --- | --- |"])
            for s in suggestions:
                lines.append(
                    f"| [{s['priority']}] | **{_md_cell(s['action'], 140)}** | `{s['effort_label']}` | {_md_cell(s['priority_reason'], 180)} |"
                )

        single_areas = [w for w in people.get("who_knows_what", []) if w["single_contributor"]]
        if single_areas:
            lines.append("\n#### Single-Contributor Knowledge Areas")
            for area in single_areas[:6]:
                owner = area["people"][0]["name"] if area["people"] else "Unknown"
                lines.append(f"- **{area['label']}** — only **{owner}** has classified commits here")
        return "\n".join(lines)

    @staticmethod
    def _format_identities_section(project_name: str, people: dict[str, Any]) -> str:
        uncertain = people.get("uncertain_identity_matches", [])
        merged_people = [
            p for p in people["active_people"] + people["earlier_people"]
            if p.get("merged") or p.get("aliases")
        ]
        lead = (
            f"For **{project_name}**, **{pluralize(len(merged_people), 'contributor identity')}** were merged automatically using GitHub logins"
            + (
                f", and **{pluralize(len(uncertain), 'possible duplicate match')}** remain unconfirmed for your review on the People tab."
                if uncertain
                else ", with **0 unconfirmed duplicate matches** remaining."
            )
        )
        lines = [lead, "", "#### Proofs from Repository"]
        for mp in merged_people:
            aliases = ", ".join(mp["aliases"]) if mp.get("aliases") else "same GitHub login"
            lines.append(f"- **Merged:** **{mp['name']}** (`@{mp.get('github_login') or 'none'}`) <- `{aliases}`")
        for um in uncertain:
            lines.append(f"- **Uncertain Match:** **{um['primary_name']}** vs. **{um['secondary_name']}** — {um['reason']}")
        return "\n".join(lines)

    @staticmethod
    def _format_graph_section(
        user_msg: str,
        project_name: str,
        explorer: dict[str, Any],
        graph_data: dict[str, Any],
        neighborhoods: list[dict[str, Any]],
    ) -> str:
        counts = explorer["counts"]
        lead_parts = [
            f"**{project_name}**'s **Explorer Graph** connects **{counts['person']} people**, **{counts['theme']} themes**, "
            f"**{counts['pr']} PRs**, **{counts['commit']} commits**, **{counts['issue']} issues**, and **{counts['file']} files** "
            f"across **{counts['edges']} edges** using merged identities."
        ]
        if graph_data.get("total_nodes", 0) > 0:
            lead_parts.append(
                f"Its Neo4j graph also stores **{graph_data['total_nodes']} nodes** and **{graph_data.get('total_relationships', 0)} relationships**."
            )
        if neighborhoods:
            nb = neighborhoods[0]
            lead_parts.append(
                f"Directly querying `{nb['node_id']}` reveals **{pluralize(nb['total_neighbors'], 'direct connection')}**."
            )

        lines = [" ".join(lead_parts), "", "#### Proofs from Repository"]
        if neighborhoods:
            lines.append("#### Direct Connections of Matched Entities")
            for nb in neighborhoods[:3]:
                rel_summary = ", ".join(f"`{e['relationship']}` -> {e['neighbor_label']}" for e in nb["neighbors"][:6])
                lines.append(f"- **`{nb['node_id']}`** ({nb['total_neighbors']} connections): {rel_summary}")
        if graph_data.get("matched_subgraph"):
            for edge in graph_data["matched_subgraph"][:6]:
                lines.append(f"- Graph path: `{edge['source']}` -[:{edge['relationship']}]-> `{edge['target']}`")
        if graph_data.get("issue_references"):
            for ref in graph_data["issue_references"][:5]:
                lines.append(f"- `:REFERENCES`: Commit `{ref['commit_sha']}` (*{_md_cell(ref['commit_message'], 60)}*) -> `{ref['issue_key']}`")
        return "\n".join(lines)

    @staticmethod
    def _format_people_overview_section(
        project_name: str,
        people: dict[str, Any],
        intelligence: dict[str, Any],
    ) -> str:
        active = people["active_people"]
        earlier = people["earlier_people"]
        single_areas = [w["label"] for w in people.get("who_knows_what", []) if w["single_contributor"]]
        lead = (
            f"**{project_name}** has **{pluralize(len(active), 'active contributor')}** in the last 30 days and **{len(earlier)} earlier contributors**. "
            + (
                "Active right now: " + ", ".join(f"**{p['name']}** ({p['recent_work_summary']})" for p in active[:3]) + " "
                if active
                else "No contributors pushed commits in the last 30 days. "
            )
            + (
                f"Areas with only a single contributor include {', '.join(f'`{a}`' for a in single_areas[:4])}."
                if single_areas
                else ""
            )
        )

        lines = [lead.strip(), "", "#### Proofs from Repository"]
        if active or earlier:
            lines.extend(["| Contributor | Activity | Last Active | Focus / Feature Areas |", "| --- | --- | --- | --- |"])
            for p in active[:8]:
                name_disp = _md_link(f"**{p['name']}**", p.get("github_url"))
                lines.append(f"| {name_disp} | [Active] | {_fmt_date(p['last_active_at'])} | {_md_cell(p['recent_work_summary'], 100)} |")
            for p in earlier[:8]:
                name_disp = _md_link(f"**{p['name']}**", p.get("github_url"))
                themes_s = ", ".join(t["label"] for t in p.get("themes", [])[:3]) or "Unclassified commits only"
                lines.append(f"| {name_disp} | Earlier | {_fmt_date(p['last_active_at'])} | {_md_cell(themes_s, 100)} |")

        if people.get("who_knows_what"):
            lines.append("\n#### Who Knows What *(Based on classified commits only)*")
            lines.extend(["| Feature Theme | Coverage | Contributors |", "| --- | --- | --- |"])
            for area in people["who_knows_what"][:10]:
                cov = "[Single contributor]" if area["single_contributor"] else f"{len(area['people'])} contributors"
                names = ", ".join(m["name"] for m in area["people"])
                lines.append(f"| **{_md_cell(area['label'], 45)}** | {cov} | {_md_cell(names, 70)} |")
        return "\n".join(lines)

    @staticmethod
    def _format_prs_overview_section(
        project_name: str,
        ov: dict[str, Any],
        prs_catalog: list[dict[str, Any]],
    ) -> str:
        lead = (
            f"**{project_name}** has **{ov['total_prs']} pull requests**: **{ov['open_prs']} open**, **{ov['merged_prs']} merged**, and **{ov['closed_prs']} closed**."
        )
        if prs_catalog:
            top = prs_catalog[0]
            lead += f" The most recent pull request is **PR #{top['number']}** ([{top['state'].upper()}], *\"{top['title']}\"* by **{top['author_name']}**)."
        lines = [lead, "", "#### Proofs from Repository"]
        if prs_catalog:
            lines.extend(["| PR | Status | Title | Author | Target | Reviews |", "| --- | --- | --- | --- | --- | --- |"])
            for pr in prs_catalog[:8]:
                pr_link = _md_link(f"**#{pr['number']}**", pr.get("url"))
                lines.append(
                    f"| {pr_link} | [{pr['state'].upper()}] | {_md_cell(pr['title'], 80)} | "
                    f"{_md_cell(pr['author_name'], 30)} | `{_md_cell(pr['base_branch'], 20)}` | {pr['review_count']} |"
                )
        return "\n".join(lines)

    @staticmethod
    def _format_issues_overview_section(
        proj: dict[str, Any],
        issues_catalog: list[dict[str, Any]],
    ) -> str:
        open_iss = [i for i in issues_catalog if not i["is_closed"]]
        closed_iss = [i for i in issues_catalog if i["is_closed"]]
        lead = (
            f"**{proj['name']}** tracks **{pluralize(len(issues_catalog), 'issue')}** (**{len(open_iss)} open**, **{len(closed_iss)} closed**)."
        )
        if open_iss:
            lead += (
                f" Currently open: `{open_iss[0]['issue_key']}` (*\"{open_iss[0]['summary']}\"*)"
                + (f" — {_md_cell(open_iss[0]['description'], 180)}" if open_iss[0].get("description") else ".")
            )
        lines = [lead, "", "#### Proofs from Repository"]
        shown = (open_iss + closed_iss)[:8]
        if shown:
            lines.extend(["| Issue | State | Priority | Summary | Assignee |", "| --- | --- | --- | --- | --- |"])
            for iss in shown:
                st = "CLOSED" if iss["is_closed"] else "OPEN"
                key_disp = _md_link(f"`{iss['issue_key']}`", iss.get("url"))
                lines.append(
                    f"| {key_disp} | [{st}] | [{_md_cell(iss.get('priority') or 'Normal', 20)}] | "
                    f"{_md_cell(iss['summary'], 95)} | {_md_cell(iss.get('assignee') or 'Unassigned', 30)} |"
                )
        return "\n".join(lines)

    @staticmethod
    def _format_commits_overview_section(
        user_msg: str,
        project_name: str,
        ov: dict[str, Any],
        commits_catalog: list[dict[str, Any]],
    ) -> str:
        latest = commits_catalog[0] if commits_catalog else None
        lead = (
            f"**{project_name}** has **{ov['total_commits']} unique commits** synced "
            f"({ov['recent_commits_30d']} in the last 30 days, {ov['commits_last_7d']} in the last 7 days), "
            f"with last activity on **{_fmt_date(ov['last_activity_at'])}**."
            + (f" Latest commit: `{latest['short_sha']}` by **{latest['author_name']}** (*\"{latest['first_line']}\"*)." if latest else "")
        )
        lines = [lead, "", "#### Proofs from Repository"]
        if commits_catalog:
            lines.extend(["| Commit | Date | Author | Theme | Message |", "| --- | --- | --- | --- | --- |"])
            for c in commits_catalog[:8]:
                sha_disp = _md_link(f"`{c['short_sha']}`", c.get("github_url"))
                lines.append(
                    f"| {sha_disp} | {_fmt_date(c['committed_at'])} | {_md_cell(c['author_name'], 30)} | "
                    f"`{_md_cell(c['theme_label'], 30)}` | {_md_cell(c['first_line'], 75)} |"
                )
        return "\n".join(lines)

    @staticmethod
    def _format_setup_status_section(
        intelligence: dict[str, Any],
        graph_data: dict[str, Any],
    ) -> str:
        proj = intelligence["project"]
        health = intelligence["health"]
        timeline = intelligence["timeline"]
        people = intelligence["people"]
        job = intelligence.get("build_job")

        lead = (
            f"**{proj['name']}** is linked to `{proj['github_repo'] or 'no GitHub repo'}` "
            f"(default branch `{proj['default_branch'] or 'Unknown'}`) and was last synced on **{_fmt_date(proj['synced_at'])}**."
        )
        lines = [
            lead,
            "",
            "#### Proofs from Repository",
            "| Source / Check | Current State | Notes |",
            "| --- | --- | --- |",
            f"| **GitHub Repository** | `{proj['github_repo'] or 'Not linked'}` | Default branch: `{proj['default_branch'] or 'Unknown'}` |",
            f"| **Jira Integration** | `{proj['jira_project_key'] or 'Not linked'}` | {'Active' if proj['jira_project_key'] else 'Not configured'} |",
            f"| **Commit File Diffs** | {'Complete' if timeline.get('missing_files_count', 0) == 0 else 'Partial'} | {pluralize(timeline.get('missing_files_count', 0), 'commit')} missing `changed_files` |",
            f"| **Graph Backend** | `{job['status']}` | {_md_cell(job.get('message') or '', 70)} |"
            if job
            else f"| **Graph Backend** | {'Neo4j active' if graph_data.get('neo4j_available') else 'Explorer active'} | Derived from synced Postgres records |",
        ]
        if health.get("missing_notes"):
            lines.append("\n- **GitHub Health Unknowns:** " + "; ".join(health["missing_notes"]))
        if people.get("uncertain_identity_matches"):
            lines.append(
                f"- **Pending Identity Confirmations:** {pluralize(len(people['uncertain_identity_matches']), 'possible duplicate match')} on the People tab."
            )
        return "\n".join(lines)

    @staticmethod
    def _format_topic_search_section(
        user_msg: str,
        intelligence: dict[str, Any],
        retrieval: dict[str, Any],
        q_style: str,
    ) -> str:
        proj_name = intelligence["project"]["name"]
        kw = ", ".join(f"`{t}`" for t in retrieval["query_tokens"][:6])
        prs = retrieval["topic_prs"]
        issues = retrieval["topic_issues"]
        commits = retrieval["topic_commits"]
        merged_prs = [p for p in prs if p["state"] == "merged"]
        open_issues = [i for i in issues if not i["is_closed"]]
        closed_issues = [i for i in issues if i["is_closed"]]

        # Synthesize clear verbal answer directly addressing Yes/No, Who, Why/How, or What
        answer_sentences: list[str] = []
        if q_style == "yes_no":
            if merged_prs or commits:
                if open_issues and not any("add " in c["first_line"].lower() and any(t in c["first_line"].lower() for t in retrieval["query_tokens"]) for c in commits):
                    # Both open issue AND partially related commits exist, e.g. CORS implemented in PR #1 while JWT missing in Issue #2
                    if open_issues:
                        oi = open_issues[0]
                        answer_sentences.append(
                            f"**Not completely / not yet on those routes** — Open issue **`{oi['issue_key']}`** (*\"{oi['summary']}\"*) notes: "
                            + (_md_cell(oi["description"], 260) if oi.get("description") else f"status is `{oi['status']}`.")
                        )
                else:
                    src = (
                        f"merged **PR #{merged_prs[0]['number']}** (*\"{merged_prs[0]['title']}\"*)"
                        if merged_prs
                        else f"commit `{commits[0]['short_sha']}` (*\"{commits[0]['first_line']}\"*)"
                    )
                    detail = f" ({_md_cell(merged_prs[0]['body'], 220)})" if merged_prs and merged_prs[0].get("body") else ""
                    answer_sentences.append(f"**Yes** — repository records confirm this in {src}{detail}.")
            elif open_issues:
                oi = open_issues[0]
                desc = f" — specifically: {_md_cell(oi['description'], 280)}" if oi.get("description") else "."
                answer_sentences.append(
                    f"**Not yet.** This is currently tracked as an **open issue** (**`{oi['issue_key']}`**: *\"{oi['summary']}\"*, status `{oi['status']}`){desc} "
                    f"No commits or merged PRs in `{proj_name}` implement it yet."
                )
            elif closed_issues:
                ci = closed_issues[0]
                answer_sentences.append(
                    f"**Yes** — closed issue **`{ci['issue_key']}`** (*\"{ci['summary']}\"*) records that this work was completed (`{ci['status']}`)."
                )
        elif q_style == "who":
            actors: list[str] = []
            for c in commits:
                if c["author_name"] not in actors:
                    actors.append(c["author_name"])
            for pr in prs:
                if pr["author_name"] not in actors:
                    actors.append(pr["author_name"])
            actor_s = ", ".join(f"**{a}**" for a in actors[:4]) or "unknown contributors"
            top_item = (
                f"**PR #{prs[0]['number']}** (*\"{prs[0]['title']}\"*)"
                if prs
                else f"commit `{commits[0]['short_sha']}` (*\"{commits[0]['first_line']}\"* on {_fmt_date(commits[0]['committed_at'])})"
                if commits
                else f"issue `{issues[0]['issue_key']}`"
            )
            answer_sentences.append(f"{actor_s} worked on this, evidenced in {top_item}.")

        if not answer_sentences:
            actors_all: list[str] = []
            touched_dirs: list[str] = []
            date_points: list[str] = []
            for c in commits:
                if c.get("author_name") and c["author_name"] not in actors_all:
                    actors_all.append(c["author_name"])
                if c.get("committed_at"):
                    date_points.append(c["committed_at"][:10])
                for fp in c.get("clean_files", []):
                    d = fp.split("/", 1)[0] if "/" in fp else fp
                    if d not in touched_dirs:
                        touched_dirs.append(d)
            for pr in prs:
                if pr.get("author_name") and pr["author_name"] not in actors_all:
                    actors_all.append(pr["author_name"])

            if q_style == "how_many":
                answer_sentences.append(
                    f"Across **`{proj_name}`**, there are **{pluralize(len(prs), 'matching PR')}**, "
                    f"**{pluralize(len(issues), 'matching issue')}**, and **{pluralize(len(commits), 'top matching commit')}** "
                    f"for {kw or 'your query'}."
                )
            elif q_style == "when" and date_points:
                earliest_d = min(date_points)
                latest_d = max(date_points)
                span_txt = f"between **{earliest_d}** and **{latest_d}**" if earliest_d != latest_d else f"on **{latest_d}**"
                top_c = commits[0]
                answer_sentences.append(
                    f"Work on {kw or 'this topic'} occurred {span_txt}, most recently in commit `{top_c['short_sha']}` by **{top_c['author_name']}** (*\"{top_c['first_line']}\"*)."
                )
            else:
                parts_synth: list[str] = []
                asks_open_issues = bool(re.search(r"\b(?:open\s+issues?|issues?|bugs?|tickets?)\b", user_msg, re.I))
                asks_prs_focus = bool(re.search(r"\b(?:prs?|pull requests?)\b", user_msg, re.I))

                if asks_open_issues and issues:
                    shown_iss = open_issues[:2] if open_issues else issues[:2]
                    iss_bits = []
                    for iss in shown_iss:
                        desc = _clean_prose_text(iss.get("description") or "", 160)
                        iss_bits.append(
                            f"**`{iss['issue_key']}`** (*\"{iss['summary']}\"*)"
                            + (f": {desc}" if desc else "")
                        )
                    parts_synth.append(
                        f"Found **{pluralize(len(open_issues or issues), 'matching issue')}** for {kw or 'this topic'} — "
                        + "; ".join(iss_bits)
                        + "."
                    )
                if merged_prs and (asks_prs_focus or not asks_open_issues):
                    pr0 = merged_prs[0]
                    pr_desc = _clean_prose_text(pr0.get("body") or "", 220)
                    parts_synth.append(
                        f"**PR #{pr0['number']}** (*\"{pr0['title']}\"*) by **{pr0['author_name']}**"
                        + (f" addresses this: {pr_desc}" if pr_desc else " shipped changes for this area")
                        + "."
                    )
                elif prs and (asks_prs_focus or not asks_open_issues):
                    pr0 = prs[0]
                    pr_desc = _clean_prose_text(pr0.get("body") or "", 220)
                    parts_synth.append(
                        f"**PR #{pr0['number']}** [{pr0['state'].upper()}] (*\"{pr0['title']}\"*) by **{pr0['author_name']}**"
                        + (f" covers this: {pr_desc}" if pr_desc else " tracks this change")
                        + "."
                    )

                if not asks_open_issues:
                    if open_issues:
                        oi = open_issues[0]
                        oi_desc = _clean_prose_text(oi.get("description") or "", 200)
                        parts_synth.append(
                            f"**Open issue `{oi['issue_key']}`** (*\"{oi['summary']}\"*) remains open"
                            + (f" — {oi_desc}" if oi_desc else "")
                            + "."
                        )
                    elif closed_issues:
                        ci = closed_issues[0]
                        parts_synth.append(f"**Closed issue `{ci['issue_key']}`** (*\"{ci['summary']}\"*) documents completed work.")

                if commits and not prs:
                    c0 = commits[0]
                    parts_synth.append(
                        f"Most recently (`{_fmt_date(c0['committed_at'])}`), **{c0['author_name']}** committed *\"{c0['first_line']}\"* (`{c0['short_sha']}`)."
                    )

                if actors_all or touched_dirs:
                    meta_bits: list[str] = []
                    if touched_dirs:
                        meta_bits.append("primarily touching " + ", ".join(f"`{d}`" for d in touched_dirs[:4]))
                    if actors_all:
                        meta_bits.append("with contributions from **" + "**, **".join(actors_all[:4]) + "**")
                    if date_points:
                        meta_bits.append(f"active through **{_fmt_date(max(date_points))}**")
                    parts_synth.append("Overall activity spans " + " ".join(meta_bits) + ".")

                answer_sentences.append(" ".join(parts_synth))

        lines = [" ".join(answer_sentences), "", f"#### Proofs from Repository *(matched {kw})*"]
        for iss in issues[:4]:
            st = "CLOSED" if iss["is_closed"] else "OPEN"
            iss_link = _md_link(f"`{iss['issue_key']}`", iss.get("url"))
            desc_s = f" — {_md_cell(iss['description'], 160)}" if iss.get("description") else ""
            lines.append(f"- **Issue {iss_link}** [{st}]: {iss['summary']}{desc_s}")
        for pr in prs[:4]:
            pr_link = _md_link(f"**PR #{pr['number']}**", pr.get("url"))
            lines.append(f"- {pr_link} [{pr['state'].upper()}] by **{pr['author_name']}**: {pr['title']}")
            if pr.get("changed_files"):
                lines.append("  - Files: " + ", ".join(f"`{f}`" for f in pr["changed_files"][:8]))
        for c in commits[:6]:
            sha_disp = _md_link(f"`{c['short_sha']}`", c.get("github_url"))
            files_s = " — Files: " + ", ".join(f"`{f}`" for f in c["clean_files"][:5]) if c["clean_files"] else ""
            lines.append(f"- {sha_disp} ({_fmt_date(c['committed_at'])}) by **{c['author_name']}**: {_md_cell(c['first_line'], 85)}{files_s}")
        return "\n".join(lines)

    @staticmethod
    def _format_project_overview_section(
        user_msg: str,
        intelligence: dict[str, Any],
        explorer: dict[str, Any],
        graph_data: dict[str, Any],
        *,
        no_direct_hits: bool = False,
        unmatched_terms: list[str] | None = None,
    ) -> str:
        proj = intelligence["project"]
        ov = intelligence["overview"]
        timeline = intelligence["timeline"]
        health = intelligence["health"]
        next_steps = intelligence["next_steps"]
        explorer_counts = explorer["counts"]
        profile = infer_project_purpose_and_stack(intelligence)

        if no_direct_hits:
            terms_str = ", ".join(f"`{t}`" for t in (unmatched_terms or [])[:4])
            hint_line = (
                f"I searched across all **{ov['total_commits']} unique commits**, **{ov['total_prs']} PRs**, "
                f"**{ov['total_issues']} issues**, and **{len(intelligence['files_catalog'])} tracked files** in "
                f"**{proj['name']}**, and did not find records directly matching"
                + (f" {terms_str}." if terms_str else " that question.")
            )
            lines = [hint_line, ""]
            if profile.get("capability_notes"):
                lines.append(
                    f"For context, **{proj['name']}** focuses on **"
                    + "**, **".join(profile["capability_notes"][:4])
                    + "** — you can ask about its purpose, project health, next priorities, contributors, or specific files/PRs."
                )
            else:
                lines.append(
                    "Note that AgentGraph-SE indexes repository metadata, commit history, PRs, issues, and changed file paths rather than runtime secrets or full source code."
                )
            lines.extend([
                "",
                "#### Verified Project Scope",
                f"- **Project:** **{proj['name']}** (`{proj['github_repo'] or 'No repo'}`)",
                f"- **Tracked Data:** **{ov['total_commits']} unique commits**, {ov['total_prs']} PRs, {ov['total_issues']} issues, {len(intelligence['files_catalog'])} files (last synced {_fmt_date(proj['synced_at'])})",
            ])
            if timeline.get("missing_files_count", 0) > 0:
                lines.append(
                    f"- **Coverage Note:** File-level diffs are indexed for **{ov['total_commits'] - timeline['missing_files_count']} of {ov['total_commits']} commits** ({timeline['missing_files_count']} older commits have metadata only)."
                )
            elif ov["total_commits"] >= 4500:
                lines.append(
                    f"- **Coverage Note:** Synced window covers the latest **{ov['total_commits']} commits**."
                )
            return "\n".join(lines)

        cap_phrase = (
            f" focused on **{', '.join(profile['capability_notes'][:3])}**"
            if profile.get("capability_notes")
            else ""
        )
        lead = (
            f"**{proj['name']}** is a synced software project{cap_phrase}. "
            f"So far it has **{ov['total_commits']} unique commits**, **{ov['open_prs']} open / {ov['merged_prs']} merged PRs**, "
            f"**{ov['open_issues']} open / {ov['closed_issues']} closed issues**, and **{ov['all_time_contributors_count']} contributors** "
            f"({ov['active_30d_count']} active in the last 30 days)."
        )
        lines = [
            lead,
            "",
            f"- **Recent momentum:** {ov['summary']}",
        ]
        if next_steps.get("suggestions"):
            top = next_steps["suggestions"][0]
            lines.append(f"- **Top recommended next step:** **{top['action']}** ({top['priority']} priority)")

        lines.extend([
            "",
            "#### Proofs & Repository Snapshot",
            "| Dimension | Current Snapshot |",
            "| --- | --- |",
            f"| **Commits** | **{ov['total_commits']} unique commits** ({ov['recent_commits_30d']} in last 30d, {ov['commits_last_7d']} in last 7d) |",
            f"| **Contributors** | {ov['active_30d_count']} active in last 30d ({ov['all_time_contributors_count']} all-time" + (f", {ov['merged_identities_count']} merged" if ov["merged_identities_count"] else "") + ") |",
            f"| **Pull Requests & Issues** | {ov['open_prs']} open / {ov['merged_prs']} merged PRs · {ov['open_issues']} open / {ov['closed_issues']} closed issues |",
            f"| **GitHub Health** | {_md_cell(health['summary'], 140)} |",
            f"| **Knowledge Graph** | {explorer_counts['person']} people, {explorer_counts['theme']} themes, {explorer_counts['pr']} PRs, {explorer_counts['file']} files" + (f" · Neo4j: {graph_data['total_nodes']} nodes, {graph_data['total_relationships']} rels" if graph_data.get("total_nodes", 0) > 0 else "") + " |",
        ])
        if timeline.get("themes_summary"):
            lines.append(
                "- **Main Themes:** "
                + ", ".join(f"`{t['label']}` ({t['commit_count']})" for t in timeline["themes_summary"][:5])
            )
        return "\n".join(lines)

    def _legacy_extractive_reasoning(
        self,
        user_msg: str,
        project: Project,
        repo_data: dict[str, Any],
        sprint_data: dict[str, Any],
        graph_data: dict[str, Any],
    ) -> str:
        """Preserve direct unit-test compatibility when `_extractive_reasoning` is called with mock dicts."""
        msg_lower = user_msg.lower()

        issue_match = re.search(r"\b([A-Z]+-\d+|#\d+)\b", user_msg, re.IGNORECASE)
        if issue_match:
            key = issue_match.group(1).upper()
            found_issue = next(
                (i for i in sprint_data.get("sample_open_issues", []) if i["key"].upper() == key),
                None,
            )
            found_ref = next(
                (r for r in graph_data.get("issue_references", []) if r["issue_key"].upper() == key),
                None,
            )
            if found_issue or found_ref:
                title = found_issue["summary"] if found_issue else found_ref["issue_summary"]
                status = found_issue["status"] if found_issue else found_ref["issue_status"]
                out = [f"### Analysis for Issue `{key}`: **{title}**\n"]
                out.append(f"- **Status:** `{status}`")
                if found_issue:
                    out.append(f"- **Priority:** {found_issue.get('priority', 'Normal')}")
                    out.append(f"- **Assignee:** {found_issue.get('assignee') or 'Unassigned'}")
                    out.append(f"- **Source:** {found_issue.get('source', '').upper()}")
                if found_ref:
                    out.append("\n#### Knowledge Graph Connections:")
                    out.append(f"- Referenced by Commit `{found_ref['commit_sha']}`: \"{found_ref['commit_message']}\"")
                    out.append(f"- **Author:** {found_ref['author']}")
                    out.append("- Relationship: `(:Commit)-[:REFERENCES]->(:Issue)`")
                return "\n".join(out)

        if any(w in msg_lower for w in ["graph", "node", "relationship", "topology", "neo4j"]):
            total_nodes = graph_data.get("total_nodes", 0)
            total_rels = graph_data.get("total_relationships", 0)
            nodes_by_lbl = graph_data.get("nodes_by_label", {})
            rels_by_type = graph_data.get("relationships_by_type", {})
            refs = graph_data.get("issue_references", [])
            collabs = graph_data.get("developer_collaboration", [])
            hotspots = graph_data.get("top_hotspots", [])

            lines = [f"### Knowledge Graph Overview for **{project.name}**\n"]
            if total_nodes == 0:
                lines.append(
                    f"No Knowledge Graph nodes are built for **{project.name}** yet "
                    f"({repo_data.get('total_commits', 0)} commits, {sprint_data.get('total_issues', 0)} issues)."
                )
                return "\n".join(lines)

            lines.append(f"The knowledge graph currently contains **{total_nodes} nodes** and **{total_rels} relationships**.\n")
            lines.append("#### Node Breakdown:")
            for lbl, cnt in nodes_by_lbl.items():
                lines.append(f"- **`{lbl}`**: {cnt} nodes")
            if rels_by_type:
                lines.append("\n#### Relationship Breakdown:")
                for rt, cnt in rels_by_type.items():
                    lines.append(f"- **`:{rt}`**: {cnt} relationships")
            if refs:
                lines.append("\n#### Synced Issue References (`:REFERENCES`):")
                for r in refs[:4]:
                    lines.append(f"- Commit `{r['commit_sha']}` linked to issue **`{r['issue_key']}`** ({r['issue_summary']})")
            if collabs:
                lines.append("\n#### Developer Collaboration (`:WORKED_WITH`):")
                for c in collabs[:3]:
                    lines.append(f"- **{c['dev1']}** & **{c['dev2']}** (weight: {c['collaborations']})")
            if hotspots:
                lines.append("\n#### Modification Hotspots (`:MODIFIED`):")
                for h in hotspots[:3]:
                    lines.append(f"- `{h['path']}` ({h['modifications']} commit modifications)")
            return "\n".join(lines)

        if any(w in msg_lower for w in ["developer", "contributor", "who", "author", "team"]):
            contribs = repo_data.get("contributors", [])
            collabs = graph_data.get("developer_collaboration", [])
            lines = [f"### Team & Developer Activity for **{project.name}**\n"]
            for c in contribs[:5]:
                lines.append(f"- **{c['name']}** ({c['email']}): **{c['commits']}** commits")
            for cl in collabs[:4]:
                lines.append(f"- Collaboration: **{cl['dev1']}** & **{cl['dev2']}** ({cl['collaborations']} shared)")
            return "\n".join(lines)

        if any(w in msg_lower for w in ["issue", "sprint", "risk", "block", "jira"]):
            blockers = sprint_data.get("blockers", [])
            lines = [f"### Sprint & Issue Status for **{project.name}**\n"]
            lines.append(f"- **Total Issues:** {sprint_data.get('total_issues', 0)} | **Open:** {sprint_data.get('open_issues', 0)}")
            for b in blockers[:5]:
                lines.append(f"- **`{b['key']}`** [{b['priority']}]: {b['summary']} ({b['status']})")
            return "\n".join(lines)

        return (
            f"### Project Intelligence Summary: **{project.name}**\n"
            f"- **Commits:** {repo_data.get('total_commits', 0)}\n"
            f"- **Issues:** {sprint_data.get('total_issues', 0)}\n"
            f"- **Graph:** {graph_data.get('total_nodes', 0)} nodes, {graph_data.get('total_relationships', 0)} relationships"
        )

    def _extract_relevant_evidence(
        self,
        *,
        intelligence: dict[str, Any],
        retrieval: dict[str, Any],
        graph_data: dict[str, Any],
    ) -> list[CopilotEvidence]:
        """Select concrete evidence pills directly tied to the user's question."""
        evidence: list[CopilotEvidence] = []
        seen: set[tuple[str, str]] = set()

        def _add(ev: CopilotEvidence) -> None:
            key = (ev.type, ev.id)
            if key not in seen:
                seen.add(key)
                evidence.append(ev)

        for c in retrieval["matched_commits"][:3]:
            _add(
                CopilotEvidence(
                    type="commit",
                    id=c["sha"],
                    title=f"Commit {c['short_sha']}: {c['first_line'][:55]}",
                    detail=f"Author: {c['author_name']} | Date: {_fmt_date(c['committed_at'])}",
                )
            )
        for pr in retrieval["matched_prs"][:3]:
            _add(
                CopilotEvidence(
                    type="pull_request",
                    id=str(pr["number"]),
                    title=f"PR #{pr['number']}: {pr['title']}",
                    detail=f"Status: {pr['state'].upper()} | Author: {pr['author_name']} | Reviews: {pr['review_count']}",
                )
            )
        for iss in retrieval["matched_issues"][:3]:
            _add(
                CopilotEvidence(
                    type="issue",
                    id=iss["issue_key"],
                    title=f"Issue {iss['issue_key']}: {iss['summary']}",
                    detail=f"Status: {iss['status']} | Priority: {iss.get('priority') or 'Normal'}",
                )
            )
        for p in retrieval["matched_people"][:2]:
            _add(
                CopilotEvidence(
                    type="developer",
                    id=p["id"],
                    title=f"Contributor: {p['name']}",
                    detail=p["recent_work_summary"],
                )
            )
        for th in retrieval["matched_themes"][:2]:
            _add(
                CopilotEvidence(
                    type="theme",
                    id=th["theme_id"],
                    title=f"Theme: {th['label']}",
                    detail=f"{pluralize(th['commit_count'], 'commit')}",
                )
            )
        for fl in retrieval["matched_files"][:3]:
            _add(
                CopilotEvidence(
                    type="file",
                    id=fl["path"],
                    title=f"File: {fl['path']}",
                    detail=f"Modified in {pluralize(fl['modifications'], 'commit')}",
                )
            )
        if "health" in retrieval["intents"]:
            cards = retrieval["matched_health_cards"] or intelligence["health"]["cards"][:3]
            for hc in cards[:3]:
                _add(
                    CopilotEvidence(
                        type="health_check",
                        id=hc["id"],
                        title=f"{hc['title']}: {hc['status_label']}",
                        detail=hc["metric_summary"],
                    )
                )
        if "next_steps" in retrieval["intents"]:
            for ns in intelligence["next_steps"]["suggestions"][:3]:
                _add(
                    CopilotEvidence(
                        type="next_step",
                        id=ns["id"],
                        title=f"[{ns['priority']}] {ns['action'][:60]}",
                        detail=ns["priority_reason"],
                    )
                )
        for tc in retrieval["topic_commits"][:2]:
            _add(
                CopilotEvidence(
                    type="commit",
                    id=tc["sha"],
                    title=f"Commit {tc['short_sha']}: {tc['first_line'][:55]}",
                    detail=f"Author: {tc['author_name']} | Theme: {tc['theme_label']}",
                )
            )

        # Backfill with top project/graph evidence when question is broad
        if len(evidence) < 5:
            exp_counts = intelligence["explorer_graph"]["counts"]
            if graph_data.get("total_nodes", 0) > 0:
                _add(
                    CopilotEvidence(
                        type="graph_node",
                        id="graph_topology",
                        title=f"Knowledge Graph: {graph_data['total_nodes']} Nodes",
                        detail=", ".join(
                            f"{k}: {v}" for k, v in graph_data.get("nodes_by_label", {}).items() if v > 0
                        ),
                    )
                )
            elif exp_counts["person"] + exp_counts["theme"] + exp_counts["pr"] > 0:
                _add(
                    CopilotEvidence(
                        type="graph_node",
                        id="explorer_graph",
                        title=f"Explorer Graph: {exp_counts['person']} People, {exp_counts['theme']} Themes",
                        detail=f"{exp_counts['pr']} PRs, {exp_counts['file']} files, {exp_counts['edges']} connections",
                    )
                )
            for c in intelligence["commits_catalog"][:2]:
                _add(
                    CopilotEvidence(
                        type="commit",
                        id=c["sha"],
                        title=f"Commit {c['short_sha']}: {c['first_line'][:55]}",
                        detail=f"Author: {c['author_name']} | Date: {_fmt_date(c['committed_at'])}",
                    )
                )
            for pr in intelligence["prs_catalog"][:2]:
                _add(
                    CopilotEvidence(
                        type="pull_request",
                        id=str(pr["number"]),
                        title=f"PR #{pr['number']}: {pr['title']}",
                        detail=f"Status: {pr['state'].upper()} | Author: {pr['author_name']}",
                    )
                )
            for fl in intelligence["files_catalog"][:2]:
                _add(
                    CopilotEvidence(
                        type="file",
                        id=fl["path"],
                        title=f"Hotspot: {fl['path']}",
                        detail=f"Modified in {pluralize(fl['modifications'], 'commit')}",
                    )
                )

        return evidence[:8]

    def _build_structured_ui_payload(
        self,
        *,
        user_msg: str,
        full_answer: str,
        intelligence: dict[str, Any],
        retrieval: dict[str, Any],
        graph_data: dict[str, Any],
        workspace_projects: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Build clean visual verdict, verbal prose (proof blocks split out), key facts, and proof cards."""
        proj = intelligence["project"]
        ov = intelligence["overview"]
        health = intelligence["health"]
        next_steps = intelligence["next_steps"]
        intents = set(retrieval.get("intents", []))
        github_repo = proj.get("github_repo")
        default_branch = proj.get("default_branch") or "main"

        # 1. Build rich, directly clickable Proof Cards tied strictly to the asked question
        proofs: list[CopilotProofCard] = []
        seen_proofs: set[tuple[str, str]] = set()

        def _push_proof(card: CopilotProofCard) -> None:
            k = (card.type, card.id)
            if k not in seen_proofs:
                seen_proofs.add(k)
                proofs.append(card)

        for iss in (retrieval["matched_issues"] + retrieval["topic_issues"])[:4]:
            _push_proof(
                CopilotProofCard(
                    type="issue",
                    id=iss["issue_key"],
                    title=f"{iss['issue_key']}: {iss['summary']}",
                    subtitle=f"{iss.get('source', 'github').upper()} · Assignee: {iss.get('assignee') or 'Unassigned'}",
                    excerpt=_clean_prose_text(iss.get("description") or f"Status: {iss['status']}", 360),
                    status="CLOSED" if iss["is_closed"] else "OPEN",
                    url=iss.get("url") or (
                        f"https://github.com/{github_repo}/issues/{iss['issue_key'].lstrip('#')}"
                        if github_repo and iss["issue_key"].startswith("#")
                        else None
                    ),
                    meta={
                        "priority": iss.get("priority") or "Normal",
                        "workflow_status": iss["status"],
                        "linked_commits": [c["sha"] for c in iss.get("linked_commits", [])[:5]],
                        "linked_prs": [f"PR #{p['number']}" for p in iss.get("linked_prs", [])[:4]],
                    },
                )
            )

        for pr in (retrieval["matched_prs"] + retrieval["topic_prs"])[:4]:
            _push_proof(
                CopilotProofCard(
                    type="pull_request",
                    id=str(pr["number"]),
                    title=f"PR #{pr['number']}: {pr['title']}",
                    subtitle=f"{pr['author_name']} · {pr['head_branch']} → {pr['base_branch']} · {pluralize(pr['review_count'], 'review')}",
                    excerpt=_clean_prose_text(pr.get("body") or f"Created {_fmt_date(pr['created_at'])}", 360),
                    status=pr["state"].upper(),
                    url=pr.get("url"),
                    files=pr.get("changed_files", [])[:15],
                    meta={
                        "reviews": pr["review_count"],
                        "commits": pr.get("commit_shas", [])[:10],
                        "merged_at": _fmt_date(pr.get("merged_at")) if pr.get("merged_at") else None,
                    },
                )
            )

        for fl in retrieval["matched_files"][:4]:
            blob_url = (
                f"https://github.com/{github_repo}/blob/{default_branch}/{fl['path']}"
                if github_repo
                else None
            )
            recent_lines = [
                f"{rc['sha']} ({_fmt_date(rc['committed_at'])}, {rc['author_name']}): {rc['first_line']}"
                for rc in fl.get("recent_commits", [])[:4]
            ]
            _push_proof(
                CopilotProofCard(
                    type="file",
                    id=fl["path"],
                    title=fl["path"],
                    subtitle=f"{pluralize(fl['modifications'], 'commit')} · Last updated {_fmt_date(fl['last_modified_at'])}",
                    excerpt=" | ".join(recent_lines[:2]) if recent_lines else "Synced file history.",
                    status=f"{fl['modifications']} edits",
                    url=blob_url,
                    files=[],
                    meta={
                        "contributors": fl.get("contributors", []),
                        "themes": fl.get("themes", []),
                        "recent_commits": recent_lines,
                    },
                )
            )

        for c in (retrieval["matched_commits"] + retrieval["topic_commits"])[:5]:
            _push_proof(
                CopilotProofCard(
                    type="commit",
                    id=c["sha"],
                    title=f"{c['short_sha']}: {c['first_line'] or '(empty commit)'}",
                    subtitle=f"{c['author_name']} · {_fmt_date(c['committed_at'])} · +{c['additions']}/-{c['deletions']}",
                    excerpt=_clean_prose_text(c["message"], 360),
                    status=c["theme_label"] if c["theme_id"] != "other" else "Unclassified",
                    url=c.get("github_url"),
                    files=c.get("clean_files", [])[:15],
                    meta={
                        "branch": c.get("branch"),
                        "linked_prs": c.get("linked_pr_numbers", []),
                        "linked_issues": c.get("linked_issue_keys", []),
                    },
                )
            )

        for p in retrieval["matched_people"][:2]:
            c_cnt = intelligence["commit_count_by_person"].get(p["id"], 0)
            p_files: list[str] = []
            for cc in intelligence["commits_catalog"]:
                if cc["author_id"] == p["id"]:
                    for fp in cc["clean_files"]:
                        if fp not in p_files:
                            p_files.append(fp)
            _push_proof(
                CopilotProofCard(
                    type="developer",
                    id=p["id"],
                    title=p["name"],
                    subtitle=f"{pluralize(c_cnt, 'commit')} · {pluralize(len(p.get('prs', [])), 'PR')} · Last active {_fmt_date(p['last_active_at'])}",
                    excerpt=p["recent_work_summary"],
                    status="Active" if p["active_last_30d"] else "Earlier",
                    url=p.get("github_url"),
                    files=p_files[:12],
                    meta={
                        "themes": [t["label"] for t in p.get("themes", [])],
                        "aliases": p.get("aliases", []),
                    },
                )
            )

        if "health" in intents:
            q_low = user_msg.lower()
            show_all = bool(re.search(r"\b(health|hygiene|all checks|github health)\b", q_low))
            h_cards = health["cards"] if show_all or not retrieval["matched_health_cards"] else retrieval["matched_health_cards"]
            for hc in h_cards[:5]:
                ev_url = next((ev.get("url") for ev in hc.get("evidence", []) if ev.get("url")), None)
                if not ev_url and github_repo and hc["id"] == "branch-protection":
                    ev_url = f"https://github.com/{github_repo}/settings/branches"
                _push_proof(
                    CopilotProofCard(
                        type="health_check",
                        id=hc["id"],
                        title=hc["title"],
                        subtitle=hc["why_it_matters"],
                        excerpt=f"{hc['metric_summary']} Fix: {hc['suggested_fix']}",
                        status=hc["status_label"],
                        url=ev_url,
                        files=[ev["label"] for ev in hc.get("evidence", [])[:6]],
                    )
                )

        if "next_steps" in intents:
            for ns in intelligence["next_steps"]["suggestions"][:4]:
                ns_url = next((lk.get("url") for lk in ns.get("evidence_links", []) if lk.get("url")), None)
                _push_proof(
                    CopilotProofCard(
                        type="next_step",
                        id=ns["id"],
                        title=ns["action"],
                        subtitle=f"{ns['priority']} priority · {ns['effort_label']}",
                        excerpt=f"{ns['priority_reason']} — {ns['why_it_matters']}",
                        status=ns["priority"],
                        url=ns_url,
                    )
                )

        analytical = retrieval.get("analytical_result")
        if analytical:
            akind = analytical.get("kind")
            if akind == "coupling_blast_radius":
                for imp in analytical.get("impact_nodes", [])[:3]:
                    peers_s = [f"CO_CHANGED ({cp['shared_commits']}x) -> {cp['file']}" for cp in imp.get("coupled_files", [])[:5]]
                    _push_proof(
                        CopilotProofCard(
                            type="graph_node",
                            id=f"impact:{imp['file']}",
                            title=f"Impact Subgraph: {imp['file']}",
                            subtitle=f"{pluralize(imp['modifications'], 'commit')} · {len(imp.get('coupled_files', []))} coupled neighbors",
                            excerpt="; ".join(peers_s) if peers_s else "No strong co-change neighbors yet.",
                            status="High Coupling" if imp.get("coupled_files") else "Isolated",
                            url=f"https://github.com/{github_repo}/blob/{default_branch}/{imp['file']}" if github_repo else None,
                            files=[cp["file"] for cp in imp.get("coupled_files", [])[:8]],
                            meta={"contributors": imp.get("contributors", []), "connections": peers_s},
                        )
                    )
                for pair in analytical.get("top_pairs", [])[:3]:
                    _push_proof(
                        CopilotProofCard(
                            type="graph_node",
                            id=f"couple:{pair['file_a']}:{pair['file_b']}",
                            title=f"{pair['file_a']} <-> {pair['file_b']}",
                            subtitle=f"Co-changed across {pluralize(pair['shared_commits'], 'commit')}",
                            status=f"{pair['shared_commits']}x coupled",
                            files=[pair["file_a"], pair["file_b"]],
                        )
                    )
            elif akind == "subsystem_risk":
                for sub in analytical.get("subsystems", [])[:4]:
                    _push_proof(
                        CopilotProofCard(
                            type="graph_node",
                            id=f"subsystem:{sub['directory']}",
                            title=f"Module: {sub['directory']}/",
                            subtitle=f"{pluralize(sub['commit_count'], 'commit')} · {pluralize(len(sub['contributors']), 'contributor')}",
                            excerpt=sub["reason"],
                            status=f"{sub['risk_level']} Risk",
                            meta={"owners": sub["contributors"][:5], "open_issues": sub["open_issues"]},
                        )
                    )
            elif akind == "contributor_comparison":
                for cp in analytical.get("people", [])[:3]:
                    _push_proof(
                        CopilotProofCard(
                            type="developer",
                            id=cp["id"],
                            title=cp["name"],
                            subtitle=f"{pluralize(cp['commits'], 'commit')} · {pluralize(cp['prs'], 'PR')} · {cp['files_count']} files",
                            excerpt=cp["recent_work_summary"],
                            status="Active" if cp["active_30d"] else "Earlier",
                            url=cp.get("url"),
                            files=analytical.get("shared_files", [])[:8],
                        )
                    )
            elif akind == "traceability_chain":
                for ch in analytical.get("chains", [])[:2]:
                    _push_proof(
                        CopilotProofCard(
                            type="graph_node",
                            id=f"trace:{ch['root_label'][:40]}",
                            title=f"Lineage: {ch['root_label']}",
                            subtitle=f"{len(ch.get('commits', []))} commits · {len(ch.get('files', []))} files",
                            excerpt=f"PRs: {', '.join(ch.get('prs', [])) or 'None'} · Developers: {', '.join(ch.get('developers', []))}",
                            status=ch["root_status"],
                            files=ch.get("files", [])[:12],
                            meta={"issues": ch.get("issues", []), "commits": ch.get("commits", [])[:5]},
                        )
                    )
            elif akind == "jira_github_traceability":
                for ji in (analytical.get("linked_items", []) + analytical.get("unlinked_items", []))[:5]:
                    _push_proof(
                        CopilotProofCard(
                            type="issue",
                            id=ji["issue_key"],
                            title=f"{ji['issue_key']}: {ji['summary']}",
                            subtitle=f"Jira · {ji.get('sprint_name') or 'Backlog'} · {len(ji.get('linked_prs', []))} PRs · {len(ji.get('linked_commits', []))} commits",
                            status=ji["status"],
                            url=ji.get("url"),
                        )
                    )
            elif akind == "compound_filter":
                for pr in analytical.get("prs", [])[:4]:
                    _push_proof(
                        CopilotProofCard(
                            type="pull_request",
                            id=str(pr["number"]),
                            title=f"PR #{pr['number']}: {pr['title']}",
                            subtitle=f"{pr['author_name']} · {pluralize(pr['review_count'], 'review')}",
                            excerpt=_clean_prose_text(pr.get("body") or "", 260),
                            status=pr["state"].upper(),
                            url=pr.get("url"),
                            files=pr.get("changed_files", [])[:12],
                        )
                    )
                for c in analytical.get("commits", [])[:4]:
                    _push_proof(
                        CopilotProofCard(
                            type="commit",
                            id=c["sha"],
                            title=f"{c['short_sha']}: {c['first_line']}",
                            subtitle=f"{c['author_name']} · {_fmt_date(c['committed_at'])}",
                            status=c["theme_label"],
                            url=c.get("github_url"),
                            files=c.get("clean_files", [])[:12],
                        )
                    )

        if "workspace_meta" in intents and workspace_projects:
            for wp in workspace_projects[:6]:
                wp_repo = wp.get("github_repo") or ""
                _push_proof(
                    CopilotProofCard(
                        type="project",
                        id=wp["id"],
                        title=wp["name"],
                        subtitle=wp_repo or "No repository linked",
                        status="Synced" if wp.get("synced_at") else "Not synced",
                        url=f"https://github.com/{wp_repo}" if wp_repo and "/" in wp_repo and "://" not in wp_repo else (wp_repo if wp_repo.startswith("http") else None),
                    )
                )

        if "vitality_readiness" in intents:
            for iss in [i for i in intelligence["issues_catalog"] if not i["is_closed"]][:2]:
                _push_proof(
                    CopilotProofCard(
                        type="issue",
                        id=iss["issue_key"],
                        title=f"{iss['issue_key']}: {iss['summary']}",
                        subtitle=f"{iss.get('source', 'github').upper()} · Assignee: {iss.get('assignee') or 'Unassigned'}",
                        excerpt=_clean_prose_text(iss.get("description") or "", 280),
                        status="OPEN",
                        url=iss.get("url"),
                    )
                )
            for ns in next_steps.get("suggestions", [])[:2]:
                _push_proof(
                    CopilotProofCard(
                        type="next_step",
                        id=ns["id"],
                        title=ns["action"],
                        subtitle=f"{ns['priority']} priority · {ns['effort_label']}",
                        excerpt=ns["why_it_matters"],
                        status=ns["priority"],
                    )
                )

        if not proofs:
            if "file_lookup" in intents:
                for f in intelligence["files_catalog"][:4]:
                    _push_proof(
                        CopilotProofCard(
                            type="file",
                            id=f["path"],
                            title=f["path"],
                            subtitle=f"{pluralize(f['modifications'], 'commit')} · Last updated {_fmt_date(f['last_modified_at'])}",
                            excerpt="Contributors: " + (", ".join(f["contributors"][:4]) or "Unknown"),
                            status=f"{f['modifications']} edits",
                            url=f"https://github.com/{github_repo}/blob/{default_branch}/{f['path']}" if github_repo else None,
                        )
                    )
            else:
                for pr in intelligence["prs_catalog"][:2]:
                    _push_proof(
                        CopilotProofCard(
                            type="pull_request",
                            id=str(pr["number"]),
                            title=f"PR #{pr['number']}: {pr['title']}",
                            subtitle=f"{pr['author_name']} · {pluralize(pr['review_count'], 'review')}",
                            excerpt=_clean_prose_text(pr.get("body") or "", 280),
                            status=pr["state"].upper(),
                            url=pr.get("url"),
                            files=pr.get("changed_files", [])[:12],
                        )
                    )
                for iss in [i for i in intelligence["issues_catalog"] if not i["is_closed"]][:2]:
                    _push_proof(
                        CopilotProofCard(
                            type="issue",
                            id=iss["issue_key"],
                            title=f"{iss['issue_key']}: {iss['summary']}",
                            subtitle=f"{iss.get('source', 'github').upper()} · {iss['status']}",
                            excerpt=_clean_prose_text(iss.get("description") or "", 280),
                            status="OPEN",
                            url=iss.get("url"),
                        )
                    )
                for fl in intelligence["files_catalog"][:2]:
                    _push_proof(
                        CopilotProofCard(
                            type="file",
                            id=fl["path"],
                            title=fl["path"],
                            subtitle=f"{pluralize(fl['modifications'], 'commit')} · {', '.join(fl['contributors'][:2])}",
                            status=f"{fl['modifications']} edits",
                            url=f"https://github.com/{github_repo}/blob/{default_branch}/{fl['path']}" if github_repo else None,
                        )
                    )

        # 2. Separate clean verbal prose from raw markdown proof sections so the UI isn't visually "mugged up"
        verbal_chunks: list[str] = []
        has_structured_proofs = len(proofs) > 0
        for raw_sec in re.split(r"\n+---\n+", full_answer.strip()):
            cleaned_sec = (
                re.split(r"\n+#{3,4}\s+(?:Proofs|Verified Project Scope)", raw_sec, maxsplit=1)[0].strip()
                if has_structured_proofs
                else raw_sec.strip()
            )
            if cleaned_sec:
                verbal_chunks.append(cleaned_sec)
        verbal_answer = "\n\n---\n\n".join(verbal_chunks).strip() or full_answer.strip()

        # 3. Extract sharp verdict badge + tone + crisp executive headline (never clip or duplicate paragraph 1!)
        raw_lead = verbal_answer.splitlines()[0] if verbal_answer else ""
        raw_lead = re.sub(r"^#{1,6}\s+", "", raw_lead.strip())
        raw_lead = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", raw_lead)
        plain_lead = re.sub(r"[*`>]", "", raw_lead).strip()
        first_sentence = plain_lead.split(". ")[0].strip().rstrip(".")

        low_ans = verbal_answer.lower()
        verdict_badge = "Insights"
        verdict_tone: str = "info"
        verdict_title = first_sentence[:90] if len(first_sentence) <= 90 else proj["name"]

        if analytical:
            akind = analytical.get("kind")
            if akind == "coupling_blast_radius":
                verdict_badge = "Coupling & Impact"
                verdict_tone = "info"
                t_files = analytical.get("target_files", [])
                verdict_title = (
                    f"Impact & co-change neighbors for {t_files[0]}"
                    if t_files
                    else f"Strongest co-changed module pairs in {proj['name']}"
                )[:90]
            elif akind == "subsystem_risk":
                subs = analytical.get("subsystems", [])
                high_n = sum(1 for s in subs if s["risk_level"] == "High")
                verdict_badge = "Module Risk Audit"
                verdict_tone = "warning" if high_n > 0 else "positive"
                verdict_title = f"{pluralize(high_n, 'high-risk directory')} identified across {proj['name']}"
            elif akind == "contributor_comparison":
                verdict_badge = "Contributor Comparison"
                verdict_tone = "info"
                p_names = [p["name"] for p in analytical.get("people", [])[:2]]
                verdict_title = f"Comparing {' vs. '.join(p_names)} across commits & files"[:90]
            elif akind == "traceability_chain":
                verdict_badge = "Traceability Graph"
                verdict_tone = "info"
                c0 = analytical["chains"][0]
                verdict_title = f"End-to-end graph lineage for {c0['root_label']}"[:90]
            elif akind == "jira_github_traceability":
                verdict_badge = "GitHub ↔ Jira Traceability"
                j_tot = analytical.get("jira_total", 0)
                j_lnk = analytical.get("jira_linked", 0)
                verdict_tone = "positive" if j_tot > 0 and j_lnk == j_tot else ("warning" if j_tot == 0 else "info")
                verdict_title = (
                    f"{j_lnk}/{j_tot} Jira issues linked to GitHub code changes"
                    if j_tot > 0
                    else f"No Jira issues synced yet for {proj['name']}"
                )
            elif akind == "compound_filter":
                verdict_badge = "Multi-Filter Query"
                verdict_tone = "info" if analytical.get("total_matches", 0) > 0 else "neutral"
                verdict_title = f"{analytical.get('total_matches', 0)} match(es) across filtered criteria"
        elif low_ans.startswith("**not ") or low_ans.startswith("**no ") or low_ans.startswith("no —") or low_ans.startswith("**nobody"):
            verdict_badge = "Not yet" if "not yet" in low_ans[:50] else "Action needed"
            verdict_tone = "warning"
            verdict_title = first_sentence[:92]
        elif low_ans.startswith("**yes"):
            verdict_badge = "Yes · Verified"
            verdict_tone = "positive"
            verdict_title = first_sentence[:92]
        elif "can't verify" in low_ans[:120] or "[unknown]" in low_ans[:140] or "cannot confirm" in low_ans[:80]:
            verdict_badge = "Needs token access"
            verdict_tone = "warning"
            verdict_title = first_sentence[:92]
        elif "did not find records" in low_ans:
            verdict_badge = "Not in synced data"
            verdict_tone = "neutral"
            verdict_title = f"No direct matches in {proj['name']} — here is what's tracked"
        elif "no synced" in low_ans or "doesn't have any synced activity" in low_ans:
            verdict_badge = "Not synced yet"
            verdict_tone = "warning"
            verdict_title = f"{proj['name']} is waiting for its first GitHub sync"
        elif "humor_roast" in intents:
            verdict_badge = "Repo Roast & Trivia"
            verdict_tone = "warning" if health["counts"]["needs_attention"] > 0 else "info"
            verdict_title = f"A friendly look at {proj['name']}'s actual Git habits"
        elif "casual_chat" in intents:
            verdict_badge = "Copilot Chat"
            verdict_tone = "positive"
            verdict_title = f"Synced in on {proj['name']} — ready to build, debug, or ship"
        elif "workspace_meta" in intents:
            verdict_badge = "Workspace Guide"
            verdict_tone = "info"
            verdict_title = "Existing projects, duplicates & safe re-sync behavior"
        elif "next_steps" in intents:
            suggestions = next_steps.get("suggestions", [])
            verdict_badge = "Recommended Next"
            verdict_tone = "warning" if suggestions else "positive"
            verdict_title = (
                suggestions[0]["action"][:90]
                if suggestions
                else f"No urgent blockers queued for {proj['name']}"
            )
        elif "architecture" in intents:
            verdict_badge = "Plain-English Brief"
            verdict_tone = "info"
            caps = retrieval["stack_profile"].get("capability_notes", [])
            verdict_title = _clean_prose_text(
                f"{proj['name']}: {', '.join(caps[:2])}"
                if caps
                else f"What {proj['name']} builds & how it works",
                max_len=88,
            )
        elif "health" in intents:
            needs_n = health["counts"]["needs_attention"]
            verdict_badge = "Project Health"
            verdict_tone = "warning" if needs_n > 0 else "positive"
            verdict_title = (
                f"{pluralize(needs_n, 'workflow area')} need attention on {default_branch}"
                if needs_n > 0
                else f"{proj['name']} GitHub workflow checks look healthy"
            )
        elif "vitality_readiness" in intents:
            verdict_badge = "Progress & Readiness"
            verdict_tone = "info" if ov["recent_commits_30d"] > 0 else "warning"
            verdict_title = f"{proj['name']}: {ov['total_commits']} commits · {ov['open_issues']} open issue(s)"
        elif retrieval["matched_prs"]:
            pr0 = retrieval["matched_prs"][0]
            verdict_badge = f"PR #{pr0['number']} · {pr0['state'].upper()}"
            verdict_tone = "positive" if pr0["state"] == "merged" else "info"
            verdict_title = f"PR #{pr0['number']}: {pr0['title']}"[:92]
        elif retrieval["matched_issues"]:
            iss0 = retrieval["matched_issues"][0]
            verdict_badge = f"Issue {iss0['issue_key']}"
            verdict_tone = "positive" if iss0["is_closed"] else "warning"
            verdict_title = f"{iss0['issue_key']}: {iss0['summary']}"[:92]
        elif retrieval["matched_files"]:
            fl0 = retrieval["matched_files"][0]
            verdict_badge = "File History"
            verdict_tone = "info"
            verdict_title = f"{fl0['path']} ({pluralize(fl0['modifications'], 'commit')})"
        elif retrieval["matched_people"]:
            p0 = retrieval["matched_people"][0]
            verdict_badge = "Contributor"
            verdict_tone = "info"
            verdict_title = f"{p0['name']} — {p0['recent_work_summary']}"[:92]
        elif "topic_search" in intents and (
            retrieval["topic_prs"] or retrieval["topic_issues"] or retrieval["topic_commits"]
        ):
            toks_s = ", ".join(retrieval.get("query_tokens", [])[:3])
            if retrieval["topic_issues"] and re.search(r"\b(?:issues?|bugs?)\b", user_msg, re.I):
                top_i = retrieval["topic_issues"][0]
                verdict_badge = "Matching Issues"
                verdict_tone = "warning" if not top_i["is_closed"] else "positive"
                verdict_title = f"{top_i['issue_key']}: {top_i['summary']}"[:92]
            elif retrieval["topic_prs"] and re.search(r"\b(?:prs?|pull requests?)\b", user_msg, re.I):
                top_p = retrieval["topic_prs"][0]
                verdict_badge = f"PR #{top_p['number']} · {top_p['state'].upper()}"
                verdict_tone = "positive" if top_p["state"] == "merged" else "info"
                verdict_title = f"PR #{top_p['number']}: {top_p['title']}"[:92]
            else:
                verdict_badge = f"Topic Brief · {toks_s}"[:32] if toks_s else "Topic Findings"
                verdict_tone = "info"
                verdict_title = first_sentence[:92] or f"Findings for {toks_s}"

        # 4. Build 2-4 crisp Key Facts tailored strictly to the query
        key_facts: list[CopilotKeyFact] = []
        if analytical:
            akind = analytical.get("kind")
            if akind == "coupling_blast_radius":
                pairs = analytical.get("top_pairs", [])
                imp0 = analytical.get("impact_nodes", [])
                key_facts = [
                    CopilotKeyFact(label="Target File", value=imp0[0]["file"] if imp0 else "Repository-wide", tone="info"),
                    CopilotKeyFact(label="Coupled Neighbors", value=str(len(imp0[0]["coupled_files"]) if imp0 else len(pairs))),
                    CopilotKeyFact(label="Top Pair Strength", value=f"{pairs[0]['shared_commits']} commits" if pairs else "0"),
                ]
            elif akind == "subsystem_risk":
                subs = analytical.get("subsystems", [])
                key_facts = [
                    CopilotKeyFact(label="Directories", value=str(len(subs))),
                    CopilotKeyFact(label="High Risk", value=str(sum(1 for s in subs if s["risk_level"] == "High")), tone="danger"),
                    CopilotKeyFact(label="Solo Owner", value=str(sum(1 for s in subs if s["solo_owner"])), tone="warning"),
                    CopilotKeyFact(label="Tests Tracked", value="Yes" if analytical.get("tests_present_in_repo") else "None detected"),
                ]
            elif akind == "contributor_comparison":
                ps = analytical.get("people", [])
                key_facts = [
                    CopilotKeyFact(label="Compared", value=" vs ".join(p["name"] for p in ps[:2]), tone="info"),
                    CopilotKeyFact(label="Shared Files", value=str(len(analytical.get("shared_files", [])))),
                ]
            elif akind == "traceability_chain":
                ch = analytical["chains"][0]
                key_facts = [
                    CopilotKeyFact(label="Commits", value=str(len(ch.get("commits", [])))),
                    CopilotKeyFact(label="Files Affected", value=str(len(ch.get("files", []))), tone="info"),
                    CopilotKeyFact(label="Contributors", value=str(len(ch.get("developers", [])))),
                ]
            elif akind == "jira_github_traceability":
                key_facts = [
                    CopilotKeyFact(label="Jira Issues", value=str(analytical.get("jira_total", 0)), tone="info"),
                    CopilotKeyFact(label="Linked to Code", value=str(analytical.get("jira_linked", 0)), tone="positive"),
                    CopilotKeyFact(label="Unlinked Jira", value=str(analytical.get("jira_unlinked", 0)), tone="warning" if analytical.get("jira_unlinked", 0) > 0 else "positive"),
                    CopilotKeyFact(label="PRs w/ Jira Key", value=f"{analytical.get('prs_with_jira', 0)}/{analytical.get('prs_total', 0)}"),
                ]
            elif akind == "compound_filter":
                key_facts = [
                    CopilotKeyFact(label="Matches", value=str(analytical.get("total_matches", 0)), tone="info"),
                    CopilotKeyFact(label="Filters Applied", value=str(len(analytical.get("filters", [])))),
                ]
        elif "workspace_meta" in intents and workspace_projects:
            repo_counts: dict[str, int] = {}
            for wp in workspace_projects:
                raw_r = (wp.get("github_repo") or "").strip().lower()
                if raw_r:
                    norm_r = re.sub(r"^https?://github\.com/", "", raw_r).rstrip("/")
                    repo_counts[norm_r] = repo_counts.get(norm_r, 0) + 1
            dup_count = sum(1 for c in repo_counts.values() if c > 1)
            synced_n = sum(1 for wp in workspace_projects if wp.get("synced_at"))
            key_facts = [
                CopilotKeyFact(label="Workspace Projects", value=str(len(workspace_projects)), tone="info"),
                CopilotKeyFact(label="Synced Repos", value=f"{synced_n}/{len(workspace_projects)}", tone="positive" if synced_n == len(workspace_projects) else "default"),
                CopilotKeyFact(label="Duplicate Repos", value=str(dup_count), tone="warning" if dup_count > 0 else "positive"),
            ]
        elif "next_steps" in intents:
            sug = next_steps.get("suggestions", [])
            open_i = sum(1 for i in intelligence["issues_catalog"] if not i["is_closed"])
            single_n = sum(1 for w in intelligence["people"].get("who_knows_what", []) if w["single_contributor"])
            key_facts = [
                CopilotKeyFact(label="Suggestions", value=str(len(sug)), tone="warning" if sug else "positive"),
                CopilotKeyFact(label="Top Priority", value=sug[0]["priority"] if sug else "None", tone="danger" if sug and sug[0]["priority"] == "High" else "default"),
                CopilotKeyFact(label="Open Issues", value=str(open_i), tone="warning" if open_i > 0 else "positive"),
                CopilotKeyFact(label="Solo Areas", value=str(single_n)),
            ]
        elif retrieval["matched_prs"]:
            pr0 = retrieval["matched_prs"][0]
            key_facts = [
                CopilotKeyFact(label="PR State", value=pr0["state"].upper(), tone="positive" if pr0["state"] == "merged" else "info"),
                CopilotKeyFact(label="Author", value=pr0["author_name"]),
                CopilotKeyFact(label="Reviews", value=str(pr0["review_count"]), tone="warning" if pr0["review_count"] == 0 else "positive"),
                CopilotKeyFact(label="Files Modified", value=str(len(pr0.get("changed_files", [])))),
            ]
        elif retrieval["matched_issues"]:
            iss0 = retrieval["matched_issues"][0]
            key_facts = [
                CopilotKeyFact(label="Status", value="CLOSED" if iss0["is_closed"] else "OPEN", tone="positive" if iss0["is_closed"] else "danger"),
                CopilotKeyFact(label="Priority", value=iss0.get("priority") or "Normal"),
                CopilotKeyFact(label="Assignee", value=iss0.get("assignee") or "Unassigned"),
                CopilotKeyFact(label="Linked Commits", value=str(len(iss0.get("linked_commits", [])))),
            ]
        elif retrieval["matched_files"]:
            fl0 = retrieval["matched_files"][0]
            key_facts = [
                CopilotKeyFact(label="Edits", value=pluralize(fl0["modifications"], "commit"), tone="info"),
                CopilotKeyFact(label="Contributors", value=str(len(fl0.get("contributors", [])))),
                CopilotKeyFact(label="Last Modified", value=_fmt_date(fl0["last_modified_at"])),
            ]
        elif retrieval["matched_people"]:
            p0 = retrieval["matched_people"][0]
            key_facts = [
                CopilotKeyFact(label="Activity", value="Active (30d)" if p0["active_last_30d"] else "Earlier", tone="positive" if p0["active_last_30d"] else "default"),
                CopilotKeyFact(label="Commits", value=str(intelligence["commit_count_by_person"].get(p0["id"], 0))),
                CopilotKeyFact(label="PRs", value=str(len(p0.get("prs", [])))),
                CopilotKeyFact(label="Last Active", value=_fmt_date(p0["last_active_at"])),
            ]
        elif "health" in intents:
            hc_c = health["counts"]
            key_facts = [
                CopilotKeyFact(label="Default Branch", value=default_branch),
                CopilotKeyFact(label="Needs Attention", value=str(hc_c["needs_attention"]), tone="warning" if hc_c["needs_attention"] > 0 else "positive"),
                CopilotKeyFact(label="Unverified", value=str(hc_c["unknown"]), tone="warning" if hc_c["unknown"] > 0 else "default"),
                CopilotKeyFact(label="Passing", value=str(hc_c["good"]), tone="positive"),
            ]
        elif "vitality_readiness" in intents:
            key_facts = [
                CopilotKeyFact(label="Total Commits", value=str(ov["total_commits"])),
                CopilotKeyFact(label="Last 30 Days", value=f"{ov['recent_commits_30d']} commits", tone="positive" if ov["recent_commits_30d"] > 0 else "warning"),
                CopilotKeyFact(label="Open Issues", value=str(ov["open_issues"]), tone="warning" if ov["open_issues"] > 0 else "positive"),
                CopilotKeyFact(label="Health Alerts", value=str(health["counts"]["needs_attention"]), tone="warning" if health["counts"]["needs_attention"] > 0 else "positive"),
            ]
        elif "topic_search" in intents and (retrieval["topic_issues"] or retrieval["topic_prs"] or retrieval["topic_commits"]):
            key_facts = [
                CopilotKeyFact(label="Matching Issues", value=str(len(retrieval["topic_issues"]))),
                CopilotKeyFact(label="Matching PRs", value=str(len(retrieval["topic_prs"]))),
                CopilotKeyFact(label="Matching Commits", value=str(len(retrieval["topic_commits"]))),
            ]
        else:
            key_facts = [
                CopilotKeyFact(label="Commits", value=str(ov["total_commits"])),
                CopilotKeyFact(label="PRs", value=f"{ov['open_prs']} open / {ov['merged_prs']} merged"),
                CopilotKeyFact(label="Issues", value=f"{ov['open_issues']} open / {ov['closed_issues']} closed"),
                CopilotKeyFact(label="Contributors", value=f"{ov['active_30d_count']} active / {ov['all_time_contributors_count']} total"),
            ]

        return {
            "verdict_badge": verdict_badge,
            "verdict_tone": verdict_tone,
            "verdict_title": verdict_title or proj["name"],
            "verbal_answer": verbal_answer,
            "key_facts": key_facts,
            "proofs": proofs[:8],
        }

    async def _answer_workspace_wide(
        self,
        projects: list[Project],
        user_msg: str,
        conversation_history: list[ChatMessage] | None = None,
    ) -> CopilotChatResponse:
        """Answer comparative or cross-project queries using deduplicated metrics across all projects."""
        project_summaries: list[dict[str, Any]] = []
        now_utc = datetime.now(timezone.utc)

        for p in projects:
            commits = list(
                (
                    await self.db.execute(
                        select(Commit).where(Commit.project_id == p.id)
                    )
                ).scalars().all()
            )
            prs = list(
                (
                    await self.db.execute(
                        select(PullRequest).where(PullRequest.project_id == p.id)
                    )
                ).scalars().all()
            )
            issues = list(
                (
                    await self.db.execute(
                        select(Issue).where(Issue.project_id == p.id)
                    )
                ).scalars().all()
            )

            seen_shas = set()
            unique_commits = []
            for c in commits:
                if c.sha not in seen_shas:
                    seen_shas.add(c.sha)
                    unique_commits.append(c)

            identities = resolve_contributor_identities(unique_commits, prs, now=now_utc)
            open_prs = sum(1 for pr in prs if pr.state == "open")
            open_issues = sum(1 for i in issues if not i.is_closed)

            project_summaries.append(
                {
                    "id": str(p.id),
                    "name": p.name,
                    "github_repo": p.github_repo_full_name,
                    "jira_key": p.jira_project_key,
                    "synced_at": p.synced_at.isoformat() if p.synced_at else None,
                    "total_commits": len(unique_commits),
                    "total_prs": len(prs),
                    "open_prs": open_prs,
                    "total_issues": len(issues),
                    "open_issues": open_issues,
                    "contributors": [c["name"] for c in identities["all_contributors"]],
                    "active_30d": len(identities["active_contributors_30d"]),
                }
            )

        total_commits = sum(ps["total_commits"] for ps in project_summaries)
        total_open_prs = sum(ps["open_prs"] for ps in project_summaries)
        total_open_issues = sum(ps["open_issues"] for ps in project_summaries)
        synced_count = sum(1 for ps in project_summaries if ps["synced_at"])

        workspace_proofs = [
            CopilotProofCard(
                type="project",
                id=ps["id"],
                title=ps["name"],
                subtitle=(
                    f"{ps['total_commits']} unique commits · "
                    f"{ps['total_prs']} PRs ({ps['open_prs']} open) · "
                    f"{ps['total_issues']} issues ({ps['open_issues']} open)"
                ),
                excerpt=(
                    f"Repo: {ps['github_repo'] or 'Not linked'} · "
                    f"Contributors ({len(ps['contributors'])}): {', '.join(ps['contributors'][:4]) or 'None synced'}"
                ),
                status="Synced" if ps["synced_at"] else "Not synced",
                url=f"https://github.com/{ps['github_repo']}" if ps.get("github_repo") else None,
                meta={
                    "active_30d": ps["active_30d"],
                    "jira_key": ps.get("jira_key") or "Not linked",
                },
            )
            for ps in project_summaries[:8]
        ]

        workspace_key_facts = [
            CopilotKeyFact(label="Projects", value=str(len(project_summaries)), tone="info"),
            CopilotKeyFact(label="Synced", value=f"{synced_count}/{len(project_summaries)}", tone="positive" if synced_count == len(project_summaries) else "warning"),
            CopilotKeyFact(label="Unique Commits", value=str(total_commits)),
            CopilotKeyFact(label="Open PRs / Issues", value=f"{total_open_prs} / {total_open_issues}"),
        ]

        # Try LLM on deduplicated workspace summary if configured
        llm_answer = await self._try_workspace_llm(user_msg, project_summaries, conversation_history or [])
        if llm_answer:
            return CopilotChatResponse(
                answer=llm_answer,
                verdict_badge="Workspace Overview",
                verdict_tone="info",
                verdict_title=f"{len(projects)} repositories across the workspace",
                verbal_answer=llm_answer,
                key_facts=workspace_key_facts,
                proofs=workspace_proofs,
                project_id=None,
                project_name="All Projects",
                graph_available=any(ps["total_commits"] > 0 for ps in project_summaries),
                evidence=[
                    CopilotEvidence(
                        type="project",
                        id=ps["id"],
                        title=f"Project: {ps['name']}",
                        detail=f"{ps['total_commits']} commits, {ps['total_prs']} PRs, {ps['total_issues']} issues",
                    )
                    for ps in project_summaries[:4]
                ],
                suggested_followups=[
                    f"Summarize {projects[0].name} overview and next steps",
                    f"How is GitHub health on {projects[0].name}?",
                    f"Who knows what in {projects[0].name}?",
                ],
            )

        lines = [
            f"Across the workspace there are **{len(projects)}** projects (**{synced_count}** synced), "
            f"totaling **{total_commits}** unique commits, **{total_open_prs}** open PRs, and **{total_open_issues}** open issues.\n"
        ]
        for ps in project_summaries:
            sync_state = "Synced" if ps["synced_at"] else "Not synced"
            contrib_s = ", ".join(ps["contributors"][:5]) if ps["contributors"] else "None"
            lines.append(
                f"- **{ps['name']}** ({sync_state}) — {ps['total_commits']} commits, "
                f"{ps['total_prs']} PRs ({ps['open_prs']} open), {ps['total_issues']} issues ({ps['open_issues']} open); "
                f"contributors: {contrib_s}"
            )

        lines.append(
            "\nSelect a specific project from the left rail or name it directly to inspect Timeline themes, People expertise, GitHub Health, Next Steps, or specific commits/PRs/files."
        )
        verbal_ws = "\n".join(lines)

        return CopilotChatResponse(
            answer=verbal_ws,
            verdict_badge="Workspace Overview",
            verdict_tone="info",
            verdict_title=f"{len(projects)} projects · {total_commits} unique commits across workspace",
            verbal_answer=verbal_ws,
            key_facts=workspace_key_facts,
            proofs=workspace_proofs,
            project_id=None,
            project_name="All Projects",
            graph_available=any(ps["total_commits"] > 0 for ps in project_summaries),
            evidence=[
                CopilotEvidence(
                    type="project",
                    id=ps["id"],
                    title=f"Project: {ps['name']}",
                    detail=f"{ps['total_commits']} unique commits, {ps['total_prs']} PRs, {ps['total_issues']} issues",
                )
                for ps in project_summaries[:4]
            ],
            suggested_followups=[
                f"What happened on {projects[0].name} and what should we do next?",
                f"Check GitHub health for {projects[0].name}",
                f"Who worked on what in {projects[0].name}?",
            ],
        )

    async def _try_workspace_llm(
        self,
        user_msg: str,
        project_summaries: list[dict[str, Any]],
        conversation_history: list[ChatMessage],
    ) -> str | None:
        if settings.LLM_PROVIDER == "openai" and (
            not settings.OPENAI_API_KEY or "your-openai-api-key" in settings.OPENAI_API_KEY
        ):
            return None
        if settings.LLM_PROVIDER == "anthropic" and (
            not settings.ANTHROPIC_API_KEY or "your-anthropic-api-key" in settings.ANTHROPIC_API_KEY
        ):
            return None

        system_prompt = (
            "You are AgentGraph-SE Copilot answering a workspace-level question across all projects.\n"
            "Use strictly the deduplicated metrics provided below. Never invent missing metrics.\n\n"
            f"WORKSPACE PROJECTS:\n```json\n{json.dumps(project_summaries, indent=2)}\n```"
        )
        messages = [LLMMessage(role="system", content=system_prompt)]
        for hist in conversation_history[-6:]:
            messages.append(LLMMessage(role=hist.role, content=hist.content))
        messages.append(LLMMessage(role="user", content=user_msg))

        try:
            provider = get_llm_provider()
            res = await provider.complete(messages=messages, temperature=0.15, max_tokens=1200)
            if res and res.content.strip():
                return res.content.strip()
        except Exception as exc:
            logger.warning("Workspace LLM completion failed: %s", exc)
        return None

    def _generate_followups(
        self,
        query: str,
        repo_data: dict[str, Any],
        sprint_data: dict[str, Any],
        graph_data: dict[str, Any],
        intelligence: dict[str, Any] | None = None,
        retrieval: dict[str, Any] | None = None,
    ) -> list[str]:
        """Generate grounded, context-aware follow-up suggestions tied to real entities."""
        followups: list[str] = []
        if intelligence is not None and retrieval is not None:
            proj_name = intelligence["project"]["name"]
            intents = set(retrieval["intents"])
            themes = [t for t in intelligence["timeline"]["themes_summary"] if t["id"] != "other"]
            health_needs = [
                c for c in intelligence["health"]["cards"]
                if c["status"] in ("needs_attention", "unknown")
            ]
            suggestions = intelligence["next_steps"]["suggestions"]
            blockers = sprint_data.get("blockers", [])
            files = intelligence["files_catalog"]

            if retrieval["matched_people"]:
                p = retrieval["matched_people"][0]
                followups.append(f"What files did {p['name']} modify most?")
            elif "track_changes" not in intents and intelligence["project"].get("github_repo"):
                followups.append(f"Track live GitHub changes on {proj_name}")

            if "next_steps" not in intents and suggestions:
                followups.append(f"What are the top suggested next steps for {proj_name}?")

            if "push_commit" not in intents and intelligence["project"].get("github_repo"):
                followups.append(f"Create docs/COPILOT_NOTES.md with a summary and push")

            if "humor_roast" not in intents and "casual_chat" in intents:
                followups.append(f"Roast {proj_name}'s commit history")

            if "timeline" not in intents and themes:
                followups.append(f"How was '{themes[0]['label']}' built over time?")

            if blockers and "issue_lookup" not in intents:
                followups.append(f"Tell me about issue {blockers[0]['key']}")

            if files and "file_lookup" not in intents:
                followups.append(f"Who worked on {files[0]['basename']}?")

            if "graph" not in intents:
                target = themes[0]["label"] if themes else proj_name
                followups.append(f"What is '{target}' connected to in the graph?")

            # Deduplicate preserving order
            seen: set[str] = set()
            deduped = []
            for f in followups:
                if f not in seen:
                    seen.add(f)
                    deduped.append(f)
            return deduped[:3]

        q = query.lower()
        if "graph" in q or "node" in q:
            return [
                "Which files are the biggest modification hotspots?",
                "What issues are linked to commits?",
                "How is GitHub health for this project?",
            ]
        return [
            "What should we do next?",
            "Show the timeline of features built",
            "How is GitHub health and branch protection?",
        ]
