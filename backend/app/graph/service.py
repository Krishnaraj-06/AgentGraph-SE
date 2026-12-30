"""
Graph construction service — builds Neo4j knowledge graph from Postgres data.
"""

import json
import re
from datetime import datetime
from typing import Any, Awaitable, Callable
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.db.neo4j import run_query
from app.models.engineering import Project, Commit, PullRequest, Issue
from app.graph.schema import CYPHER_TEMPLATES
from app.core.logging import get_logger
from app.db.neo4j import run_query
from app.graph.schema import CYPHER_TEMPLATES
from app.models.engineering import Commit, Project, PullRequest

logger = get_logger(__name__)

GRAPH_WRITE_BATCH_SIZE = 500
ISSUE_REFERENCE_PATTERN = re.compile(r"(?<![\w])(?:[A-Z][A-Z0-9]+-\d+|#\d+)(?!\w)", re.IGNORECASE)


class GraphConstructionService:
    """Builds and updates the Neo4j knowledge graph from relational data."""
    
    def __init__(self, db: AsyncSession):
        self._db = db

    async def get_project_graph(self, project_id: str) -> dict[str, Any]:
        """Return the persisted graph nodes and relationships for one project."""
        node_rows = await run_query(
            """
            MATCH (p:Project {id: $project_id})
            OPTIONAL MATCH (n)
            WHERE n.id = $project_id OR n.project_id = $project_id
            RETURN DISTINCT labels(n) AS labels,
                   properties(n) AS properties,
                   elementId(n) AS id
            """,
            {"project_id": project_id},
        )
        developer_rows = await run_query(
            """
            MATCH (d:Developer)-[]-(n)
            WHERE n.id = $project_id OR n.project_id = $project_id
            RETURN DISTINCT labels(d) AS labels,
                   properties(d) AS properties,
                   elementId(d) AS id
            """,
            {"project_id": project_id},
        )

        nodes_by_id: dict[str, dict[str, str]] = {}
        for row in [*node_rows, *developer_rows]:
            node_id = row["id"]
            if node_id is None:
                continue

            labels = row["labels"] or ["Node"]
            label = labels[0]
            properties = row["properties"] or {}
            title = next(
                (
                    str(properties[key])
                    for key in ("name", "message", "title", "path", "email", "sha")
                    if properties.get(key)
                ),
                label,
            )
            if label == "PullRequest" and not properties.get("title"):
                title = f"Pull request #{properties.get('number', '')}".strip()
            elif label == "Commit":
                title = title.splitlines()[0][:80]
            elif label == "Issue":
                title = str(properties.get("summary") or properties.get("issue_key") or "Issue")
            elif label == "Sprint":
                title = f"Sprint: {properties.get('name') or 'Unnamed'}"
            elif label == "Epic":
                title = f"Epic {properties.get('issue_key') or ''}: {properties.get('summary') or ''}".strip(": ")

            nodes_by_id[node_id] = {
                "id": node_id,
                "label": label,
                "title": title,
            }

        relationships = await run_query(
            """
            MATCH (source)-[r]->(target)
            WHERE elementId(source) IN $node_ids
              AND elementId(target) IN $node_ids
            RETURN elementId(source) AS source,
                   type(r) AS type,
                   elementId(target) AS target
            """,
            {"node_ids": list(nodes_by_id)},
        )
        return {
            "nodes": list(nodes_by_id.values()),
            "relationships": relationships,
        }

    async def get_project_graph_counts(self, project_id: str) -> dict[str, Any]:
        """Return lightweight label/edge counts directly from Neo4j without serializing the full graph."""
        node_rows = await run_query(
            """
            MATCH (n)
            WHERE n.id = $project_id OR n.project_id = $project_id
            RETURN head(labels(n)) AS label, count(n) AS cnt
            """,
            {"project_id": project_id},
        )
        counts_by_label: dict[str, int] = {
            r["label"]: int(r["cnt"] or 0)
            for r in node_rows
            if r.get("label")
        }
        rel_rows = await run_query(
            """
            MATCH (s)-[r]->(t)
            WHERE s.project_id = $project_id OR t.project_id = $project_id OR s.id = $project_id OR t.id = $project_id
            RETURN count(r) AS total_rels
            """,
            {"project_id": project_id},
        )
        total_rels = int((rel_rows[0].get("total_rels") if rel_rows else 0) or 0)
        return {
            "counts_by_label": counts_by_label,
            "total_nodes": sum(counts_by_label.values()),
            "total_relationships": total_rels,
        }

    async def build_project_graph(
        self,
        project_id: str,
        progress_callback: Callable[[int, str, str], Awaitable[None]] | None = None,
    ) -> dict[str, int]:
        """
        Build complete graph for a project from Postgres data.
        Returns counts of nodes and relationships created.
        """
        logger.info("Building graph for project %s", project_id)
        
        # Load project
        result = await self._db.execute(
            select(Project).where(Project.id == project_id)
        )
        project = result.scalar_one_or_none()
        if not project:
            raise ValueError(f"Project {project_id} not found")
        if progress_callback:
            await progress_callback(2, "loading", "Loading project data")
        
        stats = {
            "projects": 0,
            "developers": 0,
            "commits": 0,
            "files": 0,
            "branches": 0,
            "pull_requests": 0,
            "issues": 0,
            "sprints": 0,
            "epics": 0,
            "relationships": 0,
        }
        
        # 1. Ensure schema indexes & create project node
        await self._ensure_schema_indexes()
        await self._create_project_node(project)
        stats["projects"] = 1
        if progress_callback:
            await progress_callback(4, "project", "Created project node")
        project_id_str = str(project.id)

        issue_result = await self._db.execute(
            select(Issue).where(Issue.project_id == project_id)
        )
        issues = issue_result.scalars().all()
        issue_lookup = {issue.issue_key.casefold(): issue for issue in issues}
        issue_nodes = [
            {
                "id": f"{project_id_str}:{issue.source}:{issue.external_id}",
                "project_id": project_id_str,
                "source": issue.source,
                "issue_key": issue.issue_key,
                "summary": issue.summary[:500],
                "status": issue.status,
                "priority": issue.priority or "",
                "issue_type": getattr(issue, "issue_type", None) or "",
                "sprint_name": getattr(issue, "sprint_name", None) or "",
                "epic_key": getattr(issue, "epic_key", None) or "",
                "assignee": getattr(issue, "assignee", None) or "",
                "reporter": getattr(issue, "reporter", None) or "",
                "url": issue.url or "",
                "is_closed": issue.is_closed,
            }
            for issue in issues
        ]
        await self._run_batched(
            """
            UNWIND $rows AS row
            MERGE (i:Issue {id: row.id})
            SET i.project_id = row.project_id,
                i.source = row.source,
                i.issue_key = row.issue_key,
                i.summary = row.summary,
                i.status = row.status,
                i.priority = row.priority,
                i.issue_type = row.issue_type,
                i.sprint_name = row.sprint_name,
                i.epic_key = row.epic_key,
                i.assignee = row.assignee,
                i.reporter = row.reporter,
                i.url = row.url,
                i.is_closed = row.is_closed,
                i.updated_at = datetime()
            """,
            issue_nodes,
        )
        await self._run_batched(
            """
            UNWIND $rows AS row
            MATCH (i:Issue {id: row.id})
            MATCH (p:Project {id: row.project_id})
            MERGE (i)-[:BELONGS_TO]->(p)
            """,
            issue_nodes,
        )

        # Create Sprint & Epic nodes and link Issues -> Sprint / Epic for Jira & sprint-tracked issues
        sprint_nodes: dict[str, dict[str, Any]] = {}
        sprint_edges: list[dict[str, Any]] = []
        epic_nodes: dict[str, dict[str, Any]] = {}
        epic_edges: list[dict[str, Any]] = []
        for issue in issues:
            iid = f"{project_id_str}:{issue.source}:{issue.external_id}"
            sp_name = (getattr(issue, "sprint_name", None) or "").strip()
            if sp_name:
                if sp_name not in sprint_nodes:
                    sprint_nodes[sp_name] = {"name": sp_name, "project_id": project_id_str}
                sprint_edges.append({"issue_id": iid, "sprint_name": sp_name, "project_id": project_id_str})
            ep_key = (getattr(issue, "epic_key", None) or "").strip()
            if ep_key:
                if ep_key not in epic_nodes:
                    epic_nodes[ep_key] = {
                        "issue_key": ep_key,
                        "summary": (getattr(issue, "epic_summary", None) or ep_key)[:500],
                        "project_id": project_id_str,
                    }
                epic_edges.append({"issue_id": iid, "epic_key": ep_key, "project_id": project_id_str})

        if sprint_nodes:
            await self._run_batched(
                """
                UNWIND $rows AS row
                MERGE (s:Sprint {name: row.name, project_id: row.project_id})
                SET s.updated_at = datetime()
                WITH s, row
                MATCH (p:Project {id: row.project_id})
                MERGE (s)-[:BELONGS_TO]->(p)
                """,
                list(sprint_nodes.values()),
            )
            await self._run_batched(
                """
                UNWIND $rows AS row
                MATCH (i:Issue {id: row.issue_id})
                MATCH (s:Sprint {name: row.sprint_name, project_id: row.project_id})
                MERGE (i)-[:IN_SPRINT]->(s)
                """,
                sprint_edges,
            )
            stats["sprints"] = len(sprint_nodes)
            stats["relationships"] += len(sprint_nodes) + len(sprint_edges)

        if epic_nodes:
            await self._run_batched(
                """
                UNWIND $rows AS row
                MERGE (e:Epic {issue_key: row.issue_key, project_id: row.project_id})
                SET e.summary = row.summary, e.updated_at = datetime()
                WITH e, row
                MATCH (p:Project {id: row.project_id})
                MERGE (e)-[:BELONGS_TO]->(p)
                """,
                list(epic_nodes.values()),
            )
            await self._run_batched(
                """
                UNWIND $rows AS row
                MATCH (i:Issue {id: row.issue_id})
                MATCH (e:Epic {issue_key: row.epic_key, project_id: row.project_id})
                MERGE (i)-[:PART_OF]->(e)
                """,
                epic_edges,
            )
            stats["epics"] = len(epic_nodes)
            stats["relationships"] += len(epic_nodes) + len(epic_edges)

        stats["issues"] = len(issues)
        stats["relationships"] += len(issues)
        if progress_callback:
            await progress_callback(5, "issues", f"Loaded {len(issues)} issues")

        # 2. Load and process commits in bounded Neo4j writes.
        commits_result = await self._db.execute(
            select(Commit).where(Commit.project_id == project_id)
        )
        commits = commits_result.scalars().all()

        developers_seen = set()
        files_seen = set()
        for offset in range(0, len(commits), GRAPH_WRITE_BATCH_SIZE):
            commit_batch = commits[offset:offset + GRAPH_WRITE_BATCH_SIZE]
            commit_nodes = []
            developer_nodes = {}
            file_nodes = {}
            authored_edges = []
            project_edges = []
            file_edges = []
            issue_edges = []

            for commit in commit_batch:
                commit_nodes.append(
                    {
                        "sha": commit.sha,
                        "message": commit.message[:500],
                        "author_name": commit.author_name,
                        "committed_at": commit.committed_at.isoformat(),
                        "additions": commit.additions,
                        "deletions": commit.deletions,
                        "project_id": project_id_str,
                    }
                )
                authored_edges.append(
                    {
                        "email": commit.author_email,
                        "sha": commit.sha,
                        "timestamp": commit.committed_at.isoformat(),
                    }
                )
                project_edges.append({"sha": commit.sha, "project_id": project_id_str})
                stats["commits"] += 1
                stats["relationships"] += 2
                issue_edges.extend(
                    self._issue_reference_edges(
                        f"{commit.message}\n{getattr(commit, 'branch', None) or ''}",
                        commit.sha,
                        project_id_str,
                        issue_lookup,
                    )
                )

                if commit.author_email not in developers_seen:
                    developers_seen.add(commit.author_email)
                    developer_nodes[commit.author_email] = {
                        "email": commit.author_email,
                        "name": commit.author_name,
                    }
                    stats["developers"] += 1

                if not commit.changed_files:
                    continue
                try:
                    file_paths = json.loads(commit.changed_files)
                except json.JSONDecodeError:
                    continue
                if not isinstance(file_paths, list):
                    continue

                for path in file_paths:
                    if not isinstance(path, str):
                        continue
                    file_key = (path, project_id_str)
                    if file_key not in files_seen:
                        files_seen.add(file_key)
                        file_nodes[file_key] = {
                            "path": path,
                            "project_id": project_id_str,
                        }
                        stats["files"] += 1
                    file_edges.append(
                        {
                            "sha": commit.sha,
                            "path": path,
                            "project_id": project_id_str,
                        }
                    )
                    stats["relationships"] += 1

            await self._run_batched(
                """
                UNWIND $rows AS row
                MERGE (c:Commit {sha: row.sha})
                SET c.message = row.message,
                    c.author_name = row.author_name,
                    c.committed_at = datetime(row.committed_at),
                    c.additions = row.additions,
                    c.deletions = row.deletions,
                    c.project_id = row.project_id,
                    c.updated_at = datetime()
                """,
                commit_nodes,
            )
            await self._run_batched(
                """
                UNWIND $rows AS row
                MERGE (d:Developer {email: row.email})
                SET d.name = row.name, d.updated_at = datetime()
                WITH d, row
                MATCH (p:Project {id: $project_id})
                MERGE (d)-[:BELONGS_TO]->(p)
                """.replace("$project_id", f"'{project_id_str}'"),
                list(developer_nodes.values()),
            )
            await self._run_batched(
                """
                UNWIND $rows AS row
                MERGE (f:File {path: row.path, project_id: row.project_id})
                SET f.updated_at = datetime()
                """,
                list(file_nodes.values()),
            )
            await self._run_batched(
                """
                UNWIND $rows AS row
                MATCH (d:Developer {email: row.email})
                MATCH (c:Commit {sha: row.sha})
                MERGE (d)-[:AUTHORED {timestamp: datetime(row.timestamp)}]->(c)
                """,
                authored_edges,
            )
            await self._run_batched(
                """
                UNWIND $rows AS row
                MATCH (c:Commit {sha: row.sha})
                MATCH (p:Project {id: row.project_id})
                MERGE (c)-[:BELONGS_TO]->(p)
                """,
                project_edges,
            )
            await self._run_batched(
                """
                UNWIND $rows AS row
                MATCH (c:Commit {sha: row.sha})
                MATCH (f:File {path: row.path, project_id: row.project_id})
                MERGE (c)-[:MODIFIED]->(f)
                """,
                file_edges,
            )
            await self._run_batched(
                """
                UNWIND $rows AS row
                MATCH (c:Commit {sha: row.reference_id})
                MATCH (i:Issue {id: row.issue_id})
                MERGE (c)-[:REFERENCES]->(i)
                """,
                issue_edges,
            )
            stats["relationships"] += len(issue_edges)
            if progress_callback:
                progress = 5 + int(
                    65 * min(offset + len(commit_batch), len(commits)) / max(len(commits), 1)
                )
                await progress_callback(
                    progress,
                    "commits",
                    f"Processed {min(offset + len(commit_batch), len(commits))} of {len(commits)} commits",
                )

        if progress_callback and not commits:
            await progress_callback(70, "commits", "No commits to process")

        # 3. Load and process pull requests in bounded Neo4j writes.
        prs_result = await self._db.execute(
            select(PullRequest).where(PullRequest.project_id == project_id)
        )
        prs = prs_result.scalars().all()
        if progress_callback:
            await progress_callback(72, "pull_requests", "Building pull request relationships")

        branches_seen = set()
        for offset in range(0, len(prs), GRAPH_WRITE_BATCH_SIZE):
            pr_batch = prs[offset:offset + GRAPH_WRITE_BATCH_SIZE]
            pr_nodes = []
            pr_developers = {}
            branch_nodes = {}
            created_pr_edges = []
            project_pr_edges = []
            branch_edges = []
            issue_edges = []

            for pr in pr_batch:
                pr_nodes.append(
                    {
                        "number": pr.number,
                        "project_id": project_id_str,
                        "title": pr.title,
                        "state": pr.state,
                        "created_at": pr.created_at.isoformat(),
                        "merged_at": pr.merged_at.isoformat() if pr.merged_at else None,
                    }
                )
                author_email = f"{pr.author}@github.local"
                if author_email not in developers_seen:
                    developers_seen.add(author_email)
                    pr_developers[author_email] = {
                        "email": author_email,
                        "name": pr.author,
                    }
                    stats["developers"] += 1

                created_pr_edges.append(
                    {
                        "author_email": author_email,
                        "number": pr.number,
                        "project_id": project_id_str,
                        "timestamp": pr.created_at.isoformat(),
                    }
                )
                project_pr_edges.append(
                    {"number": pr.number, "project_id": project_id_str}
                )
                issue_edges.extend(
                    self._issue_reference_edges(
                        f"{pr.title}\n{pr.body or ''}\n{pr.head_branch or ''}",
                        pr.number,
                        project_id_str,
                        issue_lookup,
                        exclude_hash_num=pr.number,
                    )
                )
                stats["pull_requests"] += 1
                stats["relationships"] += 2

                for branch_name in [pr.base_branch, pr.head_branch]:
                    if branch_name:
                        branch_key = (branch_name, project_id_str)
                        if branch_key not in branches_seen:
                            branches_seen.add(branch_key)
                            branch_nodes[branch_key] = {
                                "name": branch_name,
                                "project_id": project_id_str,
                            }
                            stats["branches"] += 1

                if pr.base_branch and pr.head_branch:
                    branch_edges.append(
                        {
                            "number": pr.number,
                            "project_id": project_id_str,
                            "base_branch": pr.base_branch,
                            "head_branch": pr.head_branch,
                        }
                    )
                    stats["relationships"] += 2

            await self._run_batched(
                """
                UNWIND $rows AS row
                MERGE (pr:PullRequest {number: row.number, project_id: row.project_id})
                SET pr.title = row.title,
                    pr.state = row.state,
                    pr.created_at = datetime(row.created_at),
                    pr.merged_at = CASE
                        WHEN row.merged_at IS NOT NULL THEN datetime(row.merged_at)
                        ELSE null
                    END,
                    pr.updated_at = datetime()
                """,
                pr_nodes,
            )
            await self._run_batched(
                """
                UNWIND $rows AS row
                MERGE (d:Developer {email: row.email})
                SET d.name = row.name, d.updated_at = datetime()
                WITH d, row
                MATCH (p:Project {id: $project_id})
                MERGE (d)-[:BELONGS_TO]->(p)
                """.replace("$project_id", f"'{project_id_str}'"),
                list(pr_developers.values()),
            )
            pr_commit_edges = []
            for pr in pr_batch:
                raw_shas = getattr(pr, "commit_shas", None)
                if raw_shas:
                    try:
                        parsed_shas = json.loads(raw_shas)
                        if isinstance(parsed_shas, list):
                            for sha in parsed_shas:
                                if sha:
                                    pr_commit_edges.append(
                                        {
                                            "number": pr.number,
                                            "project_id": project_id_str,
                                            "sha": str(sha),
                                        }
                                    )
                    except Exception:
                        pass
            if pr_commit_edges:
                await self._run_batched(
                    """
                    UNWIND $rows AS row
                    MATCH (pr:PullRequest {number: row.number, project_id: row.project_id})
                    MATCH (c:Commit {sha: row.sha})
                    MERGE (pr)-[:INCLUDES_COMMIT]->(c)
                    """,
                    pr_commit_edges,
                )
            await self._run_batched(
                """
                UNWIND $rows AS row
                MERGE (b:Branch {name: row.name, project_id: row.project_id})
                SET b.updated_at = datetime()
                """,
                list(branch_nodes.values()),
            )
            await self._run_batched(
                """
                UNWIND $rows AS row
                MATCH (d:Developer {email: row.author_email})
                MATCH (pr:PullRequest {number: row.number, project_id: row.project_id})
                MERGE (d)-[:CREATED_PR {timestamp: datetime(row.timestamp)}]->(pr)
                """,
                created_pr_edges,
            )
            await self._run_batched(
                """
                UNWIND $rows AS row
                MATCH (pr:PullRequest {number: row.number, project_id: row.project_id})
                MATCH (p:Project {id: row.project_id})
                MERGE (pr)-[:BELONGS_TO]->(p)
                """,
                project_pr_edges,
            )
            await self._run_batched(
                """
                UNWIND $rows AS row
                MATCH (pr:PullRequest {number: row.number, project_id: row.project_id})
                MATCH (base:Branch {name: row.base_branch, project_id: row.project_id})
                MATCH (head:Branch {name: row.head_branch, project_id: row.project_id})
                MERGE (pr)-[:TARGETS_BRANCH]->(base)
                MERGE (pr)-[:FROM_BRANCH]->(head)
                """,
                branch_edges,
            )
            await self._run_batched(
                """
                UNWIND $rows AS row
                MATCH (pr:PullRequest {number: row.reference_id, project_id: row.project_id})
                MATCH (i:Issue {id: row.issue_id})
                MERGE (pr)-[:REFERENCES]->(i)
                """,
                issue_edges,
            )
            stats["relationships"] += len(issue_edges)
            if progress_callback:
                progress = 72 + int(
                    17 * min(offset + len(pr_batch), len(prs)) / max(len(prs), 1)
                )
                await progress_callback(
                    progress,
                    "pull_requests",
                    f"Processed {min(offset + len(pr_batch), len(prs))} of {len(prs)} pull requests",
                )

        if progress_callback and not prs:
            await progress_callback(89, "pull_requests", "No pull requests to process")

        # 3b. Link Issues to Developer assignees & reporters (unifying Jira + GitHub people)
        known_devs_by_key: dict[str, str] = {}
        for c in commits:
            em = (getattr(c, "author_email", None) or "").strip()
            nm = (getattr(c, "author_name", None) or "").strip()
            lg = (getattr(c, "author_login", None) or "").strip()
            if em:
                known_devs_by_key[em.lower()] = em
                if nm:
                    known_devs_by_key[nm.lower()] = em
                if lg:
                    known_devs_by_key[lg.lower()] = em
        for pr in prs:
            pr_au = (getattr(pr, "author", None) or "").strip()
            if pr_au and pr_au.lower() not in known_devs_by_key:
                known_devs_by_key[pr_au.lower()] = f"{pr_au}@github.local"

        issue_dev_nodes: dict[str, dict[str, str]] = {}
        assigned_edges: list[dict[str, str]] = []
        reported_edges: list[dict[str, str]] = []
        for issue in issues:
            iid = f"{project_id_str}:{issue.source}:{issue.external_id}"
            for field_name, target_edges in (("assignee", assigned_edges), ("reporter", reported_edges)):
                person_val = (getattr(issue, field_name, None) or "").strip()
                if not person_val:
                    continue
                email_match = known_devs_by_key.get(person_val.lower())
                if not email_match:
                    slug = re.sub(r"[^a-z0-9]+", ".", person_val.lower()).strip(".") or "user"
                    email_match = f"tracker.{slug}@jira.local"
                    known_devs_by_key[person_val.lower()] = email_match
                    if email_match not in developers_seen:
                        developers_seen.add(email_match)
                        issue_dev_nodes[email_match] = {"email": email_match, "name": person_val}
                        stats["developers"] += 1
                target_edges.append({"email": email_match, "issue_id": iid})

        if issue_dev_nodes:
            await self._run_batched(
                """
                UNWIND $rows AS row
                MERGE (d:Developer {email: row.email})
                SET d.name = row.name, d.updated_at = datetime()
                WITH d, row
                MATCH (p:Project {id: $project_id})
                MERGE (d)-[:BELONGS_TO]->(p)
                """.replace("$project_id", f"'{project_id_str}'"),
                list(issue_dev_nodes.values()),
            )
        if assigned_edges:
            await self._run_batched(
                """
                UNWIND $rows AS row
                MATCH (d:Developer {email: row.email})
                MATCH (i:Issue {id: row.issue_id})
                MERGE (d)-[:ASSIGNED_TO]->(i)
                """,
                assigned_edges,
            )
            stats["relationships"] += len(assigned_edges)
        if reported_edges:
            await self._run_batched(
                """
                UNWIND $rows AS row
                MATCH (d:Developer {email: row.email})
                MATCH (i:Issue {id: row.issue_id})
                MERGE (d)-[:REPORTED]->(i)
                """,
                reported_edges,
            )
            stats["relationships"] += len(reported_edges)

        # 4. Create collaboration & co-change coupling edges for multi-hop graph analysis
        if progress_callback:
            await progress_callback(90, "collaboration", "Building collaboration & file coupling links")
        await self._create_collaboration_edges(str(project.id))
        await self._create_cochange_edges(str(project.id))
        stats["relationships"] += 1  # approximate — actual count varies
        if progress_callback:
            await progress_callback(98, "finalizing", "Finalizing graph")
        
        logger.info("Graph construction complete for project %s: %s", project_id, stats)
        return stats

    @staticmethod
    def _issue_reference_edges(
        text: str,
        entity_id: str | int,
        project_id: str,
        issue_lookup: dict[str, Issue],
        *,
        exclude_hash_num: int | None = None,
    ) -> list[dict[str, Any]]:
        references = {
            match.group(0).casefold()
            for match in ISSUE_REFERENCE_PATTERN.finditer(text)
            if not (exclude_hash_num is not None and match.group(0) == f"#{exclude_hash_num}")
        }
        rows = []
        for reference in references:
            issue = issue_lookup.get(reference)
            if issue:
                rows.append(
                    {
                        "reference_id": entity_id,
                        "project_id": project_id,
                        "issue_id": f"{project_id}:{issue.source}:{issue.external_id}",
                    }
                )
        return rows

    async def _run_batched(
        self,
        cypher: str,
        rows: list[dict[str, Any]],
    ) -> None:
        for offset in range(0, len(rows), GRAPH_WRITE_BATCH_SIZE):
            await run_query(
                cypher,
                {"rows": rows[offset:offset + GRAPH_WRITE_BATCH_SIZE]},
            )
    
    async def _create_project_node(self, project: Project):
        await run_query(
            CYPHER_TEMPLATES["create_project"],
            {
                "project_id": str(project.id),
                "name": project.name,
                "github_repo": project.github_repo_full_name or "",
                "created_at": project.created_at.isoformat(),
            },
        )
    
    async def _create_developer_node(self, email: str, name: str):
        await run_query(
            CYPHER_TEMPLATES["create_developer"],
            {"email": email, "name": name},
        )
    
    async def _create_commit_node(self, commit: Commit):
        await run_query(
            CYPHER_TEMPLATES["create_commit"],
            {
                "sha": commit.sha,
                "message": commit.message[:500],  # truncate for graph storage
                "committed_at": commit.committed_at.isoformat(),
                "additions": commit.additions,
                "deletions": commit.deletions,
                "project_id": str(commit.project_id),
            },
        )
    
    async def _create_file_node(self, path: str, project_id: str):
        await run_query(
            CYPHER_TEMPLATES["create_file"],
            {"path": path, "project_id": project_id},
        )
    
    async def _create_branch_node(self, name: str, project_id: str):
        await run_query(
            CYPHER_TEMPLATES["create_branch"],
            {"name": name, "project_id": project_id},
        )
    
    async def _create_pull_request_node(self, pr: PullRequest):
        await run_query(
            CYPHER_TEMPLATES["create_pull_request"],
            {
                "number": pr.number,
                "project_id": str(pr.project_id),
                "title": pr.title,
                "state": pr.state,
                "created_at": pr.created_at.isoformat(),
                "merged_at": pr.merged_at.isoformat() if pr.merged_at else None,
            },
        )
    
    async def _link_commit_to_project(self, sha: str, project_id: str):
        await run_query(
            CYPHER_TEMPLATES["link_commit_to_project"],
            {"sha": sha, "project_id": project_id},
        )
    
    async def _link_developer_authored_commit(self, email: str, sha: str, timestamp: datetime):
        await run_query(
            CYPHER_TEMPLATES["link_developer_authored_commit"],
            {"email": email, "sha": sha, "timestamp": timestamp.isoformat()},
        )
    
    async def _link_commit_modified_file(self, sha: str, path: str, project_id: str):
        await run_query(
            CYPHER_TEMPLATES["link_commit_modified_file"],
            {"sha": sha, "path": path, "project_id": project_id},
        )
    
    async def _link_developer_created_pr(
        self, author_email: str, pr_number: int, project_id: str, timestamp: datetime
    ):
        await run_query(
            CYPHER_TEMPLATES["link_developer_created_pr"],
            {
                "author_email": author_email,
                "pr_number": pr_number,
                "project_id": project_id,
                "timestamp": timestamp.isoformat(),
            },
        )
    
    async def _link_pr_to_project(self, pr_number: int, project_id: str):
        await run_query(
            CYPHER_TEMPLATES["link_pr_to_project"],
            {"pr_number": pr_number, "project_id": project_id},
        )
    
    async def _link_pr_to_branches(
        self, pr_number: int, project_id: str, base_branch: str, head_branch: str
    ):
        await run_query(
            CYPHER_TEMPLATES["link_pr_to_branches"],
            {
                "pr_number": pr_number,
                "project_id": project_id,
                "base_branch": base_branch,
                "head_branch": head_branch,
            },
        )
    
    async def _ensure_schema_indexes(self) -> None:
        """Create idempotent Neo4j indexes so large repositories scale smoothly."""
        index_queries = [
            "CREATE INDEX commit_project_idx IF NOT EXISTS FOR (c:Commit) ON (c.project_id)",
            "CREATE INDEX commit_sha_idx IF NOT EXISTS FOR (c:Commit) ON (c.sha)",
            "CREATE INDEX file_project_path_idx IF NOT EXISTS FOR (f:File) ON (f.project_id, f.path)",
            "CREATE INDEX pr_project_num_idx IF NOT EXISTS FOR (pr:PullRequest) ON (pr.project_id, pr.number)",
            "CREATE INDEX issue_project_key_idx IF NOT EXISTS FOR (i:Issue) ON (i.project_id, i.issue_key)",
            "CREATE INDEX sprint_project_idx IF NOT EXISTS FOR (s:Sprint) ON (s.project_id, s.name)",
            "CREATE INDEX epic_project_idx IF NOT EXISTS FOR (e:Epic) ON (e.project_id, e.issue_key)",
            "CREATE INDEX dev_email_idx IF NOT EXISTS FOR (d:Developer) ON (d.email)",
        ]
        for q in index_queries:
            try:
                await run_query(q)
            except Exception:
                pass

    async def _create_cochange_edges(self, project_id: str) -> None:
        """Link files frequently modified together in focused commits (skip mega-formatter commits)."""
        try:
            await run_query(
                """
                MATCH (c:Commit {project_id: $project_id})
                WHERE COUNT { (c)-[:MODIFIED]->() } <= 30
                MATCH (f1:File)<-[:MODIFIED]-(c)-[:MODIFIED]->(f2:File)
                WHERE f1.project_id = $project_id AND f2.project_id = $project_id AND f1.path < f2.path
                WITH f1, f2, count(DISTINCT c) AS shared_commits
                WHERE shared_commits >= 2
                ORDER BY shared_commits DESC
                LIMIT 1500
                MERGE (f1)-[r:CO_CHANGED]-(f2)
                SET r.weight = shared_commits, r.updated_at = datetime()
                """,
                {"project_id": project_id},
            )
        except Exception:
            pass

    async def _create_collaboration_edges(self, project_id: str):
        """
        Aggregate developer collaboration inside Neo4j instead of materializing
        every developer pair in Python.
        """
        await run_query(
            """
            MATCH (d1:Developer)-[:AUTHORED]->(:Commit)-[:MODIFIED]->(f:File)
                  <-[:MODIFIED]-(:Commit)<-[:AUTHORED]-(d2:Developer)
            WHERE f.project_id = $project_id AND d1.email < d2.email
            WITH d1, d2, count(DISTINCT f) AS shared_files
            MERGE (d1)-[w:WORKED_WITH]-(d2)
            ON CREATE SET w.first_interaction = datetime()
            SET w.count = shared_files, w.weight = shared_files, w.last_interaction = datetime()
            """,
            {"project_id": project_id},
        )
    
    async def delete_project_graph(self, project_id: str):
        """
        Delete all graph nodes and relationships for a project.
        """
        logger.info("Deleting graph for project %s", project_id)
        
        # Delete all nodes belonging to project (relationships cascade)
        await run_query(
            """
            MATCH (n)
            WHERE n.project_id = $project_id OR n.id = $project_id
            DETACH DELETE n
            """,
            {"project_id": project_id},
        )
        
        logger.info("Graph deleted for project %s", project_id)
    
    async def rebuild_project_graph(self, project_id: str) -> dict[str, int]:
        """
        Delete existing graph and rebuild from scratch.
        """
        await self.delete_project_graph(project_id)
        return await self.build_project_graph(project_id)
