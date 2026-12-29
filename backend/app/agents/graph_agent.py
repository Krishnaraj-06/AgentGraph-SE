"""
Graph Agent — Inspects the Neo4j Engineering Knowledge Graph and project-scoped topology.
"""

import json
import re
import uuid
from typing import Any
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.db.neo4j import run_query
from app.models.engineering import GraphBuildJob
from app.schemas.copilot import CopilotEvidence
from app.core.logging import get_logger

logger = get_logger(__name__)

_GRAPH_SEARCH_STOPWORDS = {
    "what", "where", "which", "when", "does", "with", "from", "that", "this",
    "this", "show", "about", "graph", "node", "nodes", "relationship",
    "relationships", "topology", "neo4j", "project", "commits", "commit",
    "issues", "issue", "files", "file", "developer", "developers", "connected",
}


class GraphAgent:
    """Specialized agent for Neo4j Knowledge Graph traversal, topology, and entity relationships."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_graph_summary(self, project_id: str, search_term: str | None = None) -> dict[str, Any]:
        """Fetch Knowledge Graph metrics, relationship types, and specific topological paths."""
        project_id_str = str(project_id)
        pid_uuid = None
        try:
            pid_uuid = uuid.UUID(project_id_str)
        except (ValueError, TypeError):
            pass

        # Check Postgres for latest build job
        latest_job = None
        if pid_uuid:
            job_res = await self.db.execute(
                select(GraphBuildJob)
                .where(GraphBuildJob.project_id == pid_uuid)
                .order_by(GraphBuildJob.created_at.desc())
                .limit(1)
            )
            latest_job = job_res.scalar_one_or_none()

        build_stats = json.loads(latest_job.stats) if latest_job and latest_job.stats else None

        neo4j_available = False
        nodes_by_label: dict[str, int] = {}
        relationships_by_type: dict[str, int] = {}
        issue_references: list[dict[str, Any]] = []
        developer_collaboration: list[dict[str, Any]] = []
        top_hotspots: list[dict[str, Any]] = []
        pr_branches: list[dict[str, Any]] = []
        matched_subgraph: list[dict[str, Any]] = []

        try:
            # 1. Node counts by label
            node_counts_rows = await run_query(
                """
                MATCH (n)
                WHERE n.id = $project_id
                   OR n.project_id = $project_id
                   OR EXISTS { MATCH (n)-[:BELONGS_TO]->(:Project {id: $project_id}) }
                RETURN head(labels(n)) AS label, count(n) AS count
                """,
                {"project_id": project_id_str},
            )
            for r in node_counts_rows:
                lbl = r.get("label")
                if lbl:
                    nodes_by_label[lbl] = r.get("count", 0)

            # Developer nodes connected to project
            dev_rows = await run_query(
                """
                MATCH (d:Developer)-[]-(n)
                WHERE n.id = $project_id OR n.project_id = $project_id
                RETURN count(DISTINCT d) AS dev_count
                """,
                {"project_id": project_id_str},
            )
            if dev_rows and dev_rows[0].get("dev_count"):
                nodes_by_label["Developer"] = dev_rows[0]["dev_count"]

            # 2. Relationship counts by type
            rel_rows = await run_query(
                """
                MATCH (s)-[r]->(t)
                WHERE (s.id = $project_id OR s.project_id = $project_id)
                   OR (t.id = $project_id OR t.project_id = $project_id)
                RETURN type(r) AS rel_type, count(r) AS count
                """,
                {"project_id": project_id_str},
            )
            for r in rel_rows:
                rt = r.get("rel_type")
                if rt:
                    relationships_by_type[rt] = r.get("count", 0)

            # 3. Issue references (Commit -> Issue, strictly scoped to project)
            ref_rows = await run_query(
                """
                MATCH (c:Commit)-[r:REFERENCES]->(i:Issue)
                WHERE c.project_id = $project_id AND i.project_id = $project_id
                OPTIONAL MATCH (d:Developer)-[:AUTHORED]->(c)
                RETURN c.sha AS sha, c.message AS commit_message,
                       coalesce(d.name, c.author_name, '') AS author,
                       i.issue_key AS issue_key, i.summary AS issue_summary, i.status AS issue_status
                LIMIT 15
                """,
                {"project_id": project_id_str},
            )
            issue_references = [
                {
                    "commit_sha": r.get("sha", "")[:7],
                    "commit_message": (r.get("commit_message") or "").splitlines()[0][:60],
                    "author": r.get("author"),
                    "issue_key": r.get("issue_key"),
                    "issue_summary": r.get("issue_summary"),
                    "issue_status": r.get("issue_status"),
                }
                for r in ref_rows
            ]

            # 4. Top modified files (File hotspots in graph)
            file_rows = await run_query(
                """
                MATCH (c:Commit)-[:MODIFIED]->(f:File)
                WHERE c.project_id = $project_id OR f.project_id = $project_id
                RETURN f.path AS path, count(c) AS modifications
                ORDER BY modifications DESC
                LIMIT 10
                """,
                {"project_id": project_id_str},
            )
            top_hotspots = [
                {"path": r.get("path"), "modifications": r.get("modifications")}
                for r in file_rows
            ]

            # 5. Developer collaboration network (WORKED_WITH) strictly scoped to this project
            collab_rows = await run_query(
                """
                MATCH (p:Project {id: $project_id})<-[:BELONGS_TO]-(d1:Developer)-[r:WORKED_WITH]-(d2:Developer)-[:BELONGS_TO]->(p)
                WHERE d1.email < d2.email
                RETURN d1.name AS dev1, d2.name AS dev2, coalesce(r.weight, r.count, 1) AS weight
                ORDER BY weight DESC
                LIMIT 10
                """,
                {"project_id": project_id_str},
            )
            developer_collaboration = [
                {"dev1": r.get("dev1"), "dev2": r.get("dev2"), "collaborations": r.get("weight", 1)}
                for r in collab_rows
            ]

            # 6. PRs targeting branches
            pr_rows = await run_query(
                """
                MATCH (pr:PullRequest {project_id: $project_id})-[:TARGETS_BRANCH]->(b:Branch)
                RETURN pr.number AS number, pr.title AS title, pr.state AS state, b.name AS branch
                LIMIT 10
                """,
                {"project_id": project_id_str},
            )
            pr_branches = [
                {
                    "pr_number": r.get("number"),
                    "title": r.get("title"),
                    "state": r.get("state"),
                    "branch": r.get("branch"),
                }
                for r in pr_rows
            ]

            # 7. Search term subgraph lookup in Neo4j scoped to project
            if search_term:
                terms = [
                    tok
                    for tok in re.findall(r"[a-zA-Z0-9_./-]{3,}", search_term.lower())
                    if tok not in _GRAPH_SEARCH_STOPWORDS
                ][:5]
                if terms:
                    search_rows = await run_query(
                        """
                        MATCH (n)-[r]-(m)
                        WHERE (n.project_id = $project_id OR (n)-[:BELONGS_TO]->(:Project {id: $project_id}))
                          AND (m.id = $project_id OR m.project_id = $project_id OR (m)-[:BELONGS_TO]->(:Project {id: $project_id}))
                          AND ANY(term IN $terms WHERE
                            toLower(coalesce(n.name, '')) CONTAINS term OR
                            toLower(coalesce(n.path, '')) CONTAINS term OR
                            toLower(coalesce(n.issue_key, '')) CONTAINS term OR
                            toLower(coalesce(n.summary, '')) CONTAINS term OR
                            toLower(coalesce(n.title, '')) CONTAINS term OR
                            toLower(coalesce(n.sha, '')) STARTS WITH term OR
                            toLower(coalesce(n.message, '')) CONTAINS term
                          )
                        RETURN head(labels(n)) AS src_type,
                               coalesce(n.name, n.path, n.issue_key, n.title, left(n.sha, 7), '') AS src_label,
                               type(r) AS rel_type,
                               head(labels(m)) AS dst_type,
                               coalesce(m.name, m.path, m.issue_key, m.title, left(m.sha, 7), '') AS dst_label
                        LIMIT 15
                        """,
                        {"project_id": project_id_str, "terms": terms},
                    )
                    matched_subgraph = [
                        {
                            "source_type": row.get("src_type"),
                            "source": row.get("src_label"),
                            "relationship": row.get("rel_type"),
                            "target_type": row.get("dst_type"),
                            "target": row.get("dst_label"),
                        }
                        for row in search_rows
                        if row.get("src_label") and row.get("dst_label")
                    ]

            neo4j_available = True
        except Exception as exc:
            logger.warning("Neo4j query failed or Neo4j unavailable: %s", exc)
            neo4j_available = False

        total_nodes = sum(nodes_by_label.values())
        total_relationships = sum(relationships_by_type.values())

        # If Neo4j counts returned zero or empty, but recorded build job completed with stats:
        if (total_nodes == 0 or not neo4j_available) and build_stats:
            nodes_by_label = {
                "Project": build_stats.get("projects", 1),
                "Developer": build_stats.get("developers", 0),
                "Commit": build_stats.get("commits", 0),
                "File": build_stats.get("files", 0),
                "Branch": build_stats.get("branches", 0),
                "PullRequest": build_stats.get("pull_requests", 0),
                "Issue": build_stats.get("issues", 0),
            }
            nodes_by_label = {k: v for k, v in nodes_by_label.items() if v > 0}
            total_nodes = sum(nodes_by_label.values())
            total_relationships = build_stats.get("relationships", 0)
            if "MODIFIED" not in relationships_by_type and total_relationships > 0:
                relationships_by_type["MODIFIED"] = total_relationships

        return {
            "neo4j_available": neo4j_available or (total_nodes > 0),
            "build_job_status": latest_job.status if latest_job else None,
            "build_job_stage": latest_job.stage if latest_job else None,
            "build_stats": build_stats,
            "total_nodes": total_nodes,
            "total_relationships": total_relationships,
            "nodes_by_label": nodes_by_label,
            "relationships_by_type": relationships_by_type,
            "issue_references": issue_references,
            "developer_collaboration": developer_collaboration,
            "top_hotspots": top_hotspots,
            "pr_branches": pr_branches,
            "matched_subgraph": matched_subgraph,
        }

    def extract_evidence(self, summary: dict[str, Any]) -> list[CopilotEvidence]:
        """Extract structured evidence from graph summary."""
        evidence: list[CopilotEvidence] = []
        if summary.get("total_nodes", 0) > 0:
            evidence.append(
                CopilotEvidence(
                    type="graph_node",
                    id="graph_topology",
                    title=f"Knowledge Graph Topology: {summary.get('total_nodes')} Nodes",
                    detail=", ".join(f"{lbl}: {cnt}" for lbl, cnt in summary.get("nodes_by_label", {}).items() if cnt > 0)
                           or f"From recorded build stats: {summary.get('total_nodes')} nodes",
                )
            )

        for ref in summary.get("issue_references", [])[:3]:
            evidence.append(
                CopilotEvidence(
                    type="graph_relationship",
                    id=f"{ref['commit_sha']}->{ref['issue_key']}",
                    title=f"REFERENCES: Commit {ref['commit_sha']} -> Issue {ref['issue_key']}",
                    detail=f"{ref['issue_summary']} (Status: {ref['issue_status']}, Author: {ref['author']})",
                )
            )

        for hotspot in summary.get("top_hotspots", [])[:2]:
            evidence.append(
                CopilotEvidence(
                    type="file",
                    id=hotspot["path"],
                    title=f"Graph Hotspot: {hotspot['path']}",
                    detail=f"{hotspot['modifications']} commit modifications in graph",
                )
            )

        for collab in summary.get("developer_collaboration", [])[:2]:
            evidence.append(
                CopilotEvidence(
                    type="graph_relationship",
                    id=f"{collab['dev1']}<->{collab['dev2']}",
                    title=f"WORKED_WITH: {collab['dev1']} & {collab['dev2']}",
                    detail=f"Weight: {collab['collaborations']} co-modified commits/files",
                )
            )

        return evidence
