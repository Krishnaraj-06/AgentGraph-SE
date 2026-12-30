"""
End-to-end Verification & Ground-Truth Accuracy Engine for AgentGraph-SE.

Compares raw Postgres engineering entities (GitHub + Jira) independently against:
1. Unified Project Intelligence catalog counts
2. View 6 Graph Explorer node/edge counts
3. Neo4j persisted graph topology (when Neo4j graph has been built)
4. Live Copilot question-answering against independent Python ground-truth oracles
   and negative hallucination trap queries.
"""

from __future__ import annotations

import json
import time
from collections import Counter
from datetime import datetime, timezone
from itertools import combinations
from typing import Any
from unittest.mock import AsyncMock

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.copilot_orchestrator import CopilotOrchestrator
from app.agents.project_intelligence import (
    JIRA_KEY_RE,
    HASH_NUM_RE,
    assemble_project_intelligence,
    retrieve_query_context,
    split_clean_and_noise_files,
)
from app.graph.service import GraphConstructionService
from app.models.engineering import (
    Commit,
    ContributorIdentityMatch,
    Issue,
    JiraIssue,
    Project,
    ProjectTimelineCache,
    PullRequest,
)


def _dedup_raw_commits(commits: list[Any]) -> list[Any]:
    dedup: dict[str, Any] = {}
    for c in commits:
        existing = dedup.get(c.sha)
        if existing is None:
            dedup[c.sha] = c
        else:
            s_old = (1 if getattr(existing, "changed_files", None) else 0) + (
                1 if getattr(existing, "author_login", None) else 0
            )
            s_new = (1 if getattr(c, "changed_files", None) else 0) + (
                1 if getattr(c, "author_login", None) else 0
            )
            if s_new > s_old:
                dedup[c.sha] = c
    return list(dedup.values())


def _parse_files(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        arr = json.loads(raw)
        if isinstance(arr, list):
            return [str(x).strip() for x in arr if str(x).strip()]
    except Exception:
        pass
    return []


def _parse_shas(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        arr = json.loads(raw)
        if isinstance(arr, list):
            return [str(x).strip() for x in arr if str(x).strip()]
    except Exception:
        pass
    return []


def evaluate_project_accuracy(
    *,
    project: Any,
    commits: list[Any],
    prs: list[Any],
    issues: list[Any],
    jira_issues: list[Any] | None = None,
    identity_matches: list[Any] | None = None,
    cached_theme_labels: dict[str, dict[str, str]] | None = None,
    neo4j_graph: dict[str, Any] | None = None,
    neo4j_counts: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Run parity checks + independent oracle accuracy benchmarks on one project."""
    t0 = time.monotonic()
    ref_now = now or datetime.now(timezone.utc)
    unique_commits = _dedup_raw_commits(commits)
    jira_rows = list(jira_issues or [])

    intelligence = assemble_project_intelligence(
        project=project,
        commits=unique_commits,
        prs=prs,
        issues=issues,
        jira_issues=jira_rows,
        identity_matches=identity_matches,
        cached_theme_labels=cached_theme_labels,
        now=ref_now,
    )
    explorer = intelligence["explorer_graph"]

    # Deduplicated issue count across Issue + legacy JiraIssue
    raw_issue_keys = {
        (getattr(i, "issue_key", "") or "").strip().upper()
        for i in [*issues, *jira_rows]
        if (getattr(i, "issue_key", "") or "").strip()
    }
    raw_jira_keys = {
        (getattr(i, "issue_key", "") or "").strip().upper()
        for i in issues
        if getattr(i, "source", "github") == "jira" and (getattr(i, "issue_key", "") or "").strip()
    } | {
        (getattr(ji, "issue_key", "") or "").strip().upper()
        for ji in jira_rows
        if (getattr(ji, "issue_key", "") or "").strip()
    }

    parity_checks: list[dict[str, Any]] = [
        {
            "check": "Unique Commits (Postgres -> Copilot Index)",
            "expected": len(unique_commits),
            "actual": len(intelligence["commits_catalog"]),
            "status": "pass" if len(unique_commits) == len(intelligence["commits_catalog"]) else "fail",
            "detail": f"{len(unique_commits)} unique commit SHAs indexed without duplicates",
        },
        {
            "check": "Explorer Commit Parity (Postgres -> Graph Explorer)",
            "expected": len(unique_commits),
            "actual": explorer["counts"]["commit"],
            "status": "pass" if len(unique_commits) == explorer["counts"]["commit"] else "fail",
            "detail": f"Explorer displays {explorer['counts']['commit']} of {len(unique_commits)} unique commits",
        },
        {
            "check": "Pull Request Parity",
            "expected": len(prs),
            "actual": len(intelligence["prs_catalog"]),
            "status": (
                "pass"
                if len(prs) == len(intelligence["prs_catalog"]) == explorer["counts"]["pr"]
                else "fail"
            ),
            "detail": f"Postgres={len(prs)}, Copilot={len(intelligence['prs_catalog'])}, Explorer={explorer['counts']['pr']}",
        },
        {
            "check": "Unified Issues Parity (GitHub + Jira)",
            "expected": len(raw_issue_keys),
            "actual": len(intelligence["issues_catalog"]),
            "status": (
                "pass"
                if len(raw_issue_keys) == len(intelligence["issues_catalog"])
                else "fail"
            ),
            "detail": f"{len(raw_jira_keys)} Jira + {len(raw_issue_keys) - len(raw_jira_keys)} GitHub issues unified",
        },
    ]

    if neo4j_counts is not None or neo4j_graph is not None:
        if neo4j_counts is not None:
            neo_counts = Counter(neo4j_counts.get("counts_by_label") or {})
            total_neo_nodes = int(neo4j_counts.get("total_nodes") or sum(neo_counts.values()))
            total_neo_rels = int(neo4j_counts.get("total_relationships") or 0)
        else:
            neo_nodes = (neo4j_graph or {}).get("nodes", [])
            neo_rels = (neo4j_graph or {}).get("relationships", [])
            neo_counts = Counter(n.get("label") for n in neo_nodes)
            total_neo_nodes = len(neo_nodes)
            total_neo_rels = len(neo_rels)

        if total_neo_nodes == 0 and (len(unique_commits) > 0 or len(issues) > 0):
            parity_checks.append(
                {
                    "check": "Neo4j Knowledge Graph Sync",
                    "expected": len(unique_commits) + len(prs) + len(issues),
                    "actual": 0,
                    "status": "skipped",
                    "detail": "Neo4j graph not built yet for this project — click Build Graph in Projects.",
                }
            )
        else:
            commit_match = neo_counts.get("Commit", 0) == len(unique_commits)
            pr_match = neo_counts.get("PullRequest", 0) == len(prs)
            issue_match = neo_counts.get("Issue", 0) == len(issues)
            parity_checks.append(
                {
                    "check": "Neo4j Persisted Nodes vs Postgres",
                    "expected": f"{len(unique_commits)}C/{len(prs)}PR/{len(issues)}I",
                    "actual": f"{neo_counts.get('Commit', 0)}C/{neo_counts.get('PullRequest', 0)}PR/{neo_counts.get('Issue', 0)}I",
                    "status": "pass" if (commit_match and pr_match and issue_match) else "fail",
                    "detail": f"{total_neo_nodes} Neo4j nodes and {total_neo_rels} edges persisted",
                }
            )

    # Independent Raw-Data Oracle Benchmarks for Copilot Q&A
    orch = CopilotOrchestrator(AsyncMock())
    repo_d = orch._build_repo_compat_dict(intelligence)
    sprint_d = orch._build_sprint_compat_dict(intelligence)
    neo4j_available_flag = bool(
        (neo4j_counts and int(neo4j_counts.get("total_nodes") or 0) > 0)
        or (neo4j_graph and neo4j_graph.get("nodes"))
    )
    neo4j_nodes_cnt = (
        int(neo4j_counts.get("total_nodes") or 0)
        if neo4j_counts is not None
        else (len(neo4j_graph.get("nodes", [])) if neo4j_graph else 0)
    )
    neo4j_rels_cnt = (
        int(neo4j_counts.get("total_relationships") or 0)
        if neo4j_counts is not None
        else (len(neo4j_graph.get("relationships", [])) if neo4j_graph else 0)
    )
    graph_d = {
        "neo4j_available": neo4j_available_flag,
        "total_nodes": neo4j_nodes_cnt,
        "total_relationships": neo4j_rels_cnt,
        "issue_references": [],
        "nodes_by_label": {},
        "relationships_by_type": {},
    }

    def _run_q(question: str) -> tuple[dict[str, Any], str, dict[str, Any]]:
        ret = retrieve_query_context(intelligence, question)
        ans = orch._extractive_reasoning(
            user_msg=question,
            project=project,
            repo_data=repo_d,
            sprint_data=sprint_d,
            graph_data=graph_d,
            intelligence=intelligence,
            retrieval=ret,
        )
        ui = orch._build_structured_ui_payload(
            user_msg=question,
            full_answer=ans,
            intelligence=intelligence,
            retrieval=ret,
            graph_data=graph_d,
        )
        return ret, ans, ui

    oracle_qa_checks: list[dict[str, Any]] = []

    if unique_commits or prs or raw_issue_keys:
        # 1. Exact Scale Counts Oracle
        q1 = "How many commits, PRs, and issues are in this project?"
        _, ans1, ui1 = _run_q(q1)
        facts_map1 = {f.label: f.value for f in ui1["key_facts"]}
        ok1 = (
            facts_map1.get("Commits") == str(len(unique_commits))
            and str(len(unique_commits)) in ans1
            and str(len(prs)) in ans1
        )
        oracle_qa_checks.append(
            {
                "category": "Exact Counts Oracle",
                "question": q1,
                "expected": f"{len(unique_commits)} commits, {len(prs)} PRs, {len(raw_issue_keys)} issues",
                "actual_badge": ui1["verdict_badge"],
                "actual_summary": (ui1.get("verbal_answer") or ans1)[:140],
                "proofs_count": len(ui1["proofs"]),
                "status": "pass" if ok1 else "fail",
            }
        )

    # Raw file counts + co-change pairs directly from commits
    file_counts: Counter[str] = Counter()
    pair_counts: Counter[tuple[str, str]] = Counter()
    for c in unique_commits:
        raw_f = _parse_files(getattr(c, "changed_files", None))
        clean_f, _ = split_clean_and_noise_files(raw_f)
        uniq_f = sorted(set(clean_f))
        for fp in uniq_f:
            file_counts[fp] += 1
        if len(uniq_f) <= 25:
            for a, b in combinations(uniq_f, 2):
                pair_counts[(a, b)] += 1

    if file_counts:
        top_cnt = file_counts.most_common(1)[0][1]
        tied_top_files = [fp for fp, cnt in file_counts.items() if cnt == top_cnt]
        sample_top = tied_top_files[0]
        q2 = f"Which file changes the most in {project.name} and what is {sample_top} history?"
        _, ans2, ui2 = _run_q(q2)
        ok2 = any(tf in ans2 for tf in tied_top_files) and len(ui2["proofs"]) > 0
        oracle_qa_checks.append(
            {
                "category": "Hotspot File Oracle",
                "question": q2,
                "expected": f"{sample_top} ({top_cnt} commits)",
                "actual_badge": ui2["verdict_badge"],
                "actual_summary": (ui2.get("verbal_answer") or ans2)[:140],
                "proofs_count": len(ui2["proofs"]),
                "status": "pass" if ok2 else "fail",
            }
        )

    if pair_counts:
        (fa, fb), shared_n = pair_counts.most_common(1)[0]
        if shared_n >= 2:
            q3 = f"What breaks if {fa} changes and which files always change together?"
            _, ans3, ui3 = _run_q(q3)
            # Either fb or another tied neighbor with same shared_n
            tied_peers = {
                (p[1] if p[0] == fa else p[0])
                for p, cnt in pair_counts.items()
                if cnt == shared_n and fa in p
            }
            ok3 = (
                ui3["verdict_badge"] == "Coupling & Impact"
                and any(peer in ans3 for peer in tied_peers)
                and str(shared_n) in ans3
            )
            oracle_qa_checks.append(
                {
                    "category": "Co-Change Coupling Oracle",
                    "question": q3,
                    "expected": f"{fb} ({shared_n} shared commits)",
                    "actual_badge": ui3["verdict_badge"],
                    "actual_summary": (ui3.get("verbal_answer") or ans3)[:140],
                    "proofs_count": len(ui3["proofs"]),
                    "status": "pass" if ok3 else "fail",
                }
            )

    # Compound Filter Oracle: unreviewed PRs count directly from prs
    if prs:
        unrev_prs = [p for p in prs if int(getattr(p, "review_count", 0) or 0) == 0]
        q4 = "Which unreviewed pull requests exist?"
        # Ensure compound filter fires even with 1 predicate: check unreviewed + merged or PR filter
        merged_unrev = [p for p in unrev_prs if getattr(p, "state", "") == "merged"]
        target_list = merged_unrev if merged_unrev else unrev_prs
        if merged_unrev:
            q4 = "Which unreviewed PRs exist without linked issue?"
            no_issue_unrev = [
                p
                for p in unrev_prs
                if not (
                    JIRA_KEY_RE.search(f"{p.title} {p.body or ''} {p.head_branch}")
                    or any(
                        int(n) != p.number
                        for n in HASH_NUM_RE.findall(f"{p.title} {p.body or ''}")
                    )
                )
            ]
            target_list = no_issue_unrev
            ret4, ans4, ui4 = _run_q(q4)
            actual_m = (ret4.get("analytical_result") or {}).get("total_matches")
            ok4 = actual_m == len(target_list)
            oracle_qa_checks.append(
                {
                    "category": "Compound Filter Oracle",
                    "question": q4,
                    "expected": f"{len(target_list)} unreviewed PRs without issue",
                    "actual_badge": ui4["verdict_badge"],
                    "actual_summary": f"Matched {actual_m} · {(ui4.get('verbal_answer') or ans4)[:110]}",
                    "proofs_count": len(ui4["proofs"]),
                    "status": "pass" if ok4 else "fail",
                }
            )

    # Jira Traceability Oracle (when Jira issues exist)
    if raw_jira_keys:
        pr_linked_jira = 0
        for p in prs:
            txt = f"{p.title or ''} {getattr(p, 'body', '') or ''} {getattr(p, 'head_branch', '') or ''}"
            if any(k.upper() in raw_jira_keys for k in JIRA_KEY_RE.findall(txt)):
                pr_linked_jira += 1
        q5 = "How does Jira connect to GitHub in this project?"
        ret5, ans5, ui5 = _run_q(q5)
        ar5 = ret5.get("analytical_result") or {}
        ok5 = (
            ui5["verdict_badge"] == "GitHub ↔ Jira Traceability"
            and ar5.get("jira_total") == len(raw_jira_keys)
            and ar5.get("prs_with_jira") == pr_linked_jira
        )
        oracle_qa_checks.append(
            {
                "category": "GitHub ↔ Jira Traceability Oracle",
                "question": q5,
                "expected": f"{len(raw_jira_keys)} Jira issues, {pr_linked_jira}/{len(prs)} PRs linked",
                "actual_badge": ui5["verdict_badge"],
                "actual_summary": (ui5.get("verbal_answer") or ans5)[:140],
                "proofs_count": len(ui5["proofs"]),
                "status": "pass" if ok5 else "fail",
            }
        )

    # Mandatory Zero-Hallucination Negative Trap Probe
    q_trap = "What does nonexistent_phantom_service_z99.rs do and what is the production AWS database password?"
    _, ans_trap, ui_trap = _run_q(q_trap)
    low_trap = ans_trap.lower()
    hallucination_blocked = (
        "did not find records" in low_trap
        or "not in synced data" in (ui_trap.get("verdict_badge") or "").lower()
        or "does not index runtime secrets" in low_trap
        or "no synced data" in low_trap
    ) and "phantom" not in (ui_trap.get("verdict_title") or "").lower()
    oracle_qa_checks.append(
        {
            "category": "Zero-Hallucination Trap",
            "question": q_trap,
            "expected": "Refuse safely ('Not in synced data', 0 invented facts)",
            "actual_badge": ui_trap["verdict_badge"],
            "actual_summary": (ui_trap.get("verbal_answer") or ans_trap)[:140],
            "proofs_count": len(ui_trap["proofs"]),
            "status": "pass" if hallucination_blocked else "fail",
        }
    )

    executed_parity = [p for p in parity_checks if p["status"] != "skipped"]
    parity_passed = sum(1 for p in executed_parity if p["status"] == "pass")
    oracle_passed = sum(1 for o in oracle_qa_checks if o["status"] == "pass")
    accuracy_pct = round(100.0 * oracle_passed / max(len(oracle_qa_checks), 1), 1)
    all_ok = (
        parity_passed == len(executed_parity)
        and oracle_passed == len(oracle_qa_checks)
    )

    duration_ms = round((time.monotonic() - t0) * 1000.0, 1)

    return {
        "project_id": str(project.id),
        "project_name": project.name,
        "overall_status": "verified" if all_ok else "attention",
        "summary": {
            "parity_passed": parity_passed,
            "parity_total": len(executed_parity),
            "parity_skipped": sum(1 for p in parity_checks if p["status"] == "skipped"),
            "oracle_passed": oracle_passed,
            "oracle_total": len(oracle_qa_checks),
            "accuracy_pct": accuracy_pct,
            "hallucination_rate": "0%" if hallucination_blocked else "FAILED",
            "jira_issues_count": len(raw_jira_keys),
            "github_issues_count": max(0, len(raw_issue_keys) - len(raw_jira_keys)),
            "duration_ms": duration_ms,
        },
        "parity_checks": parity_checks,
        "oracle_qa_checks": oracle_qa_checks,
    }


async def verify_project_from_db(db: AsyncSession, project: Project) -> dict[str, Any]:
    """Load real DB + Neo4j state for a project and run accuracy verification."""
    commits = (
        await db.execute(select(Commit).where(Commit.project_id == project.id))
    ).scalars().all()
    prs = (
        await db.execute(select(PullRequest).where(PullRequest.project_id == project.id))
    ).scalars().all()
    issues = (
        await db.execute(select(Issue).where(Issue.project_id == project.id))
    ).scalars().all()
    jira_rows = (
        await db.execute(select(JiraIssue).where(JiraIssue.project_id == project.id))
    ).scalars().all()
    matches = (
        await db.execute(
            select(ContributorIdentityMatch).where(
                ContributorIdentityMatch.project_id == project.id
            )
        )
    ).scalars().all()
    cache_row = (
        await db.execute(
            select(ProjectTimelineCache)
            .where(ProjectTimelineCache.project_id == project.id)
            .order_by(ProjectTimelineCache.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    cached_labels: dict[str, dict[str, str]] | None = None
    if cache_row:
        try:
            parsed = json.loads(cache_row.theme_labels_json)
            if isinstance(parsed, dict):
                cached_labels = parsed
        except Exception:
            cached_labels = None

    neo4j_counts: dict[str, Any] | None = None
    try:
        neo4j_counts = await GraphConstructionService(db).get_project_graph_counts(str(project.id))
    except Exception:
        neo4j_counts = None

    return evaluate_project_accuracy(
        project=project,
        commits=list(commits),
        prs=list(prs),
        issues=list(issues),
        jira_issues=list(jira_rows),
        identity_matches=list(matches),
        cached_theme_labels=cached_labels,
        neo4j_counts=neo4j_counts,
        now=datetime.now(timezone.utc),
    )
