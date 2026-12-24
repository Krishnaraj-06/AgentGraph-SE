"""
Copilot Orchestrator — Multi-Agent Reasoning over Knowledge Graph, Repositories, and Sprints.
"""

import asyncio
import re
from typing import Any
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func

from app.models.engineering import Project, Commit, PullRequest, Issue, GraphBuildJob
from app.agents.repository_agent import RepositoryAgent
from app.agents.sprint_agent import SprintAgent
from app.agents.graph_agent import GraphAgent
from app.schemas.copilot import (
    ChatMessage,
    CopilotChatRequest,
    CopilotChatResponse,
    CopilotEvidence,
)
from app.core.llm import LLMMessage, get_llm_provider
from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)
settings = get_settings()


class CopilotOrchestrator:
    """Coordinates RepositoryAgent, SprintAgent, and GraphAgent to answer engineering queries."""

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
        """Process user message and return reasoned answer with graph evidence."""
        user_msg = request.message.strip()
        project_id = request.project_id

        # If project_id is not specified, check if workspace has projects or if user referenced one
        p_res = await self.db.execute(select(Project).where(Project.workspace_id == workspace_id))
        all_projects = p_res.scalars().all()

        if not all_projects:
            return CopilotChatResponse(
                answer=(
                    "No projects were found in this workspace. "
                    "Please create a project in the **Projects** tab and connect GitHub or Jira to begin."
                ),
                suggested_followups=["How do I connect a GitHub repository?", "How do I link Jira?"],
            )

        # If no project specified, check if user mentioned a project name or pick the first/active project
        active_project: Project | None = None
        if project_id:
            active_project = next((p for p in all_projects if str(p.id) == str(project_id)), None)

        if not active_project:
            # Check if user mentioned any project name
            for p in all_projects:
                if p.name.lower() in user_msg.lower() or (p.jira_project_key and p.jira_project_key.lower() in user_msg.lower()):
                    active_project = p
                    project_id = str(p.id)
                    break

        if not active_project and len(all_projects) == 1:
            active_project = all_projects[0]
            project_id = str(active_project.id)

        # Handle workspace-wide query if still no specific project selected
        if not active_project:
            return await self._answer_workspace_wide(all_projects, user_msg)

        # Gather context from all 3 agents in parallel
        repo_data, sprint_data, graph_data = await asyncio.gather(
            self.repo_agent.get_repository_summary(str(active_project.id)),
            self.sprint_agent.get_sprint_summary(str(active_project.id)),
            self.graph_agent.get_graph_summary(str(active_project.id), search_term=user_msg),
            return_exceptions=False,
        )

        # Collect evidence citations
        evidence: list[CopilotEvidence] = []
        evidence.extend(self.repo_agent.extract_evidence(repo_data))
        evidence.extend(self.sprint_agent.extract_evidence(sprint_data))
        evidence.extend(self.graph_agent.extract_evidence(graph_data))

        total_nodes = graph_data.get("total_nodes", 0)
        total_rels = graph_data.get("total_relationships", 0)
        graph_available = graph_data.get("neo4j_available", False) or total_nodes > 0

        # Try LLM provider first if configured
        llm_answer = await self._try_llm_completion(
            user_msg=user_msg,
            active_project=active_project,
            repo_data=repo_data,
            sprint_data=sprint_data,
            graph_data=graph_data,
            conversation_history=request.conversation_history,
        )

        if llm_answer:
            followups = self._generate_followups(user_msg, repo_data, sprint_data, graph_data)
            return CopilotChatResponse(
                answer=llm_answer,
                project_id=str(active_project.id),
                project_name=active_project.name,
                graph_available=graph_available,
                graph_nodes_count=total_nodes,
                graph_relationships_count=total_rels,
                evidence=evidence[:8],
                suggested_followups=followups,
            )

        # Extractive deterministic reasoning fallback
        extractive_answer = self._extractive_reasoning(
            user_msg=user_msg,
            project=active_project,
            repo_data=repo_data,
            sprint_data=sprint_data,
            graph_data=graph_data,
        )
        followups = self._generate_followups(user_msg, repo_data, sprint_data, graph_data)

        return CopilotChatResponse(
            answer=extractive_answer,
            project_id=str(active_project.id),
            project_name=active_project.name,
            graph_available=graph_available,
            graph_nodes_count=total_nodes,
            graph_relationships_count=total_rels,
            evidence=evidence[:8],
            suggested_followups=followups,
        )

    async def _try_llm_completion(
        self,
        user_msg: str,
        active_project: Project,
        repo_data: dict[str, Any],
        sprint_data: dict[str, Any],
        graph_data: dict[str, Any],
        conversation_history: list[ChatMessage],
    ) -> str | None:
        """Call LLM provider with structured system context."""
        # Check if configured API key is just a default placeholder
        if settings.LLM_PROVIDER == "openai" and (
            not settings.OPENAI_API_KEY or "your-openai-api-key" in settings.OPENAI_API_KEY
        ):
            return None
        if settings.LLM_PROVIDER == "anthropic" and (
            not settings.ANTHROPIC_API_KEY or "your-anthropic-api-key" in settings.ANTHROPIC_API_KEY
        ):
            return None

        system_prompt = self._build_system_prompt(active_project, repo_data, sprint_data, graph_data)

        messages = [LLMMessage(role="system", content=system_prompt)]
        for hist in conversation_history[-6:]:
            messages.append(LLMMessage(role=hist.role, content=hist.content))
        messages.append(LLMMessage(role="user", content=user_msg))

        try:
            provider = get_llm_provider()
            res = await provider.complete(messages=messages, temperature=0.2, max_tokens=1500)
            if res and res.content.strip():
                return res.content.strip()
        except Exception as exc:
            logger.warning("LLM provider complete() failed, falling back to extractive reasoning: %s", exc)
        return None

    def _build_system_prompt(
        self,
        project: Project,
        repo_data: dict[str, Any],
        sprint_data: dict[str, Any],
        graph_data: dict[str, Any],
    ) -> str:
        """Build high-fidelity context prompt with graph topology and engineering telemetry."""
        return f"""You are the AgentGraph-SE Engineering Copilot, an AI intelligence assistant for software engineering.
You answer questions about the software project "{project.name}" using evidence from its Engineering Knowledge Graph and repository data.

CURRENT PROJECT METRICS:
- Project Name: {project.name}
- GitHub Repo: {project.github_repo_full_name or 'Not connected'}
- Jira Key: {project.jira_project_key or 'Not connected'}
- Synced At: {project.synced_at or 'Never'}

KNOWLEDGE GRAPH TOPOLOGY (Neo4j):
- Available: {graph_data.get('neo4j_available')} (Total Nodes: {graph_data.get('total_nodes', 0)}, Total Relationships: {graph_data.get('total_relationships', 0)})
- Nodes by Type: {json.dumps(graph_data.get('nodes_by_label', {}))}
- Relationships by Type: {json.dumps(graph_data.get('relationships_by_type', {}))}
- Issue References (Commit/PR -> Issue): {json.dumps(graph_data.get('issue_references', []))}
- Developer Collaboration Network: {json.dumps(graph_data.get('developer_collaboration', []))}
- Hotspot Files in Graph: {json.dumps(graph_data.get('top_hotspots', []))}

REPOSITORY TELEMETRY:
- Total Commits: {repo_data.get('total_commits', 0)}
- Commits (last 7 days): {repo_data.get('commits_last_7d', 0)}
- Contributors: {json.dumps(repo_data.get('contributors', []))}
- Recent Commits: {json.dumps(repo_data.get('recent_commits', []))}
- Pull Requests (Total: {repo_data.get('total_prs', 0)}, Open: {repo_data.get('open_prs', 0)}, Merged: {repo_data.get('merged_prs', 0)})
- Recent PRs: {json.dumps(repo_data.get('recent_prs', []))}
- Active Branches: {json.dumps(repo_data.get('active_branches', []))}

SPRINT & ISSUE TELEMETRY:
- Total Issues: {sprint_data.get('total_issues', 0)} (Open: {sprint_data.get('open_issues', 0)}, Closed: {sprint_data.get('closed_issues', 0)})
- Priority Breakdown: {json.dumps(sprint_data.get('priority_breakdown', []))}
- Status Breakdown: {json.dumps(sprint_data.get('status_breakdown', []))}
- High-Priority Blockers: {json.dumps(sprint_data.get('blockers', []))}
- Assignee Distribution: {json.dumps(sprint_data.get('assignee_distribution', []))}
- Sample Issues: {json.dumps(sprint_data.get('sample_open_issues', []))}

INSTRUCTIONS:
1. Provide accurate, clear, evidence-based answers.
2. Directly reference specific commit SHAs, PR numbers (#), issue keys, file paths, or developer names.
3. Highlight Knowledge Graph relationships (e.g. REFERENCES links between commits and Jira issues, WORKED_WITH collaboration, MODIFIED hotspots) whenever relevant.
4. Format using clean GitHub-style Markdown with bullet points, code tags, and bold text.
5. If the project data or graph is partially built or has zero commits/issues, explain what needs to be synced or built.
"""

    def _extractive_reasoning(
        self,
        user_msg: str,
        project: Project,
        repo_data: dict[str, Any],
        sprint_data: dict[str, Any],
        graph_data: dict[str, Any],
    ) -> str:
        """Deterministic reasoning engine when LLM provider is unavailable."""
        msg_lower = user_msg.lower()

        # Check for specific issue key lookup (e.g., PROJ-123 or #42)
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
                    out.append(f"\n#### 🔗 Knowledge Graph Connections:")
                    out.append(f"- Referenced by Commit `{found_ref['commit_sha']}`: \"{found_ref['commit_message']}\"")
                    out.append(f"- **Author:** {found_ref['author']}")
                    out.append(f"- Relationship: `(:Commit)-[:REFERENCES]->(:Issue)`")
                return "\n".join(out)

        # Knowledge Graph topology / structure
        if any(w in msg_lower for w in ["graph", "node", "relationship", "topology", "neo4j"]):
            total_nodes = graph_data.get("total_nodes", 0)
            total_rels = graph_data.get("total_relationships", 0)
            nodes_by_lbl = graph_data.get("nodes_by_label", {})
            rels_by_type = graph_data.get("relationships_by_type", {})
            refs = graph_data.get("issue_references", [])
            collabs = graph_data.get("developer_collaboration", [])
            hotspots = graph_data.get("top_hotspots", [])
            build_stats = graph_data.get("build_stats")

            if total_nodes == 0 and build_stats:
                nodes_by_lbl = {
                    "Project": build_stats.get("projects", 1),
                    "Developer": build_stats.get("developers", 0),
                    "Commit": build_stats.get("commits", 0),
                    "File": build_stats.get("files", 0),
                    "Branch": build_stats.get("branches", 0),
                    "PullRequest": build_stats.get("pull_requests", 0),
                    "Issue": build_stats.get("issues", 0),
                }
                nodes_by_lbl = {k: v for k, v in nodes_by_lbl.items() if v > 0}
                total_nodes = sum(nodes_by_lbl.values())
                total_rels = build_stats.get("relationships", 0)
                if not rels_by_type and total_rels > 0:
                    rels_by_type = {"MODIFIED": total_rels}

            lines = [f"### 🌐 Knowledge Graph Overview for **{project.name}**\n"]
            if total_nodes == 0:
                lines.append(
                    f"The Knowledge Graph has not been built for **{project.name}** yet.\n\n"
                    f"- **Synced Commits:** {repo_data.get('total_commits', 0)}\n"
                    f"- **Synced Issues:** {sprint_data.get('total_issues', 0)}\n"
                    f"- **Contributors:** {len(repo_data.get('contributors', []))}\n\n"
                    "You can trigger a Knowledge Graph build from the **Knowledge Graph** tab or **Projects** page to visualize and traverse entity relationships."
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
                lines.append("\n#### 🔗 Synced Issue References (`:REFERENCES`):")
                for r in refs[:4]:
                    commit_msg = f" (\"{r['commit_message']}\")" if r.get("commit_message") else ""
                    lines.append(f"- Commit `{r['commit_sha']}`{commit_msg} linked to issue **`{r['issue_key']}`** ({r['issue_summary']})")

            if collabs:
                lines.append("\n#### 👥 Developer Collaboration (`:WORKED_WITH`):")
                for c in collabs[:3]:
                    lines.append(f"- **{c['dev1']}** & **{c['dev2']}** (weight: {c['collaborations']})")

            if hotspots:
                lines.append("\n#### 🔥 Modification Hotspots (`:MODIFIED`):")
                for h in hotspots[:3]:
                    lines.append(f"- `{h['path']}` ({h['modifications']} commit modifications)")

            return "\n".join(lines)

        # Developer / contributor / workload questions
        if any(w in msg_lower for w in ["developer", "contributor", "who", "author", "overload", "team"]):
            contribs = repo_data.get("contributors", [])
            assignees = sprint_data.get("assignee_distribution", [])
            collabs = graph_data.get("developer_collaboration", [])

            lines = [f"### 👥 Team & Developer Activity for **{project.name}**\n"]
            if not contribs and not assignees:
                lines.append("No contributor or assignee telemetry is currently available. Sync GitHub or Jira to populate team data.")
                return "\n".join(lines)

            if contribs:
                lines.append("#### Top Git Contributors:")
                for c in contribs[:5]:
                    lines.append(f"- **{c['name']}** ({c['email']}): **{c['commits']}** commits")

            if assignees:
                lines.append("\n#### Sprint Workload (Open Issues per Assignee):")
                for a in assignees:
                    lines.append(f"- **{a['assignee']}**: **{a['open_issues']}** open issues")

            if collabs:
                lines.append("\n#### Developer Collaboration in Knowledge Graph:")
                for cl in collabs[:4]:
                    lines.append(f"- **{cl['dev1']}** worked with **{cl['dev2']}** on {cl['collaborations']} shared modules/files")

            return "\n".join(lines)

        # Commit / code change questions
        if any(w in msg_lower for w in ["commit", "change", "code", "recent", "history"]):
            commits = repo_data.get("recent_commits", [])
            total = repo_data.get("total_commits", 0)
            last_7d = repo_data.get("commits_last_7d", 0)
            branches = repo_data.get("active_branches", [])

            lines = [f"### 💻 Commit Activity for **{project.name}**\n"]
            lines.append(f"- **Total Commits:** {total}")
            lines.append(f"- **Commits in last 7 days:** {last_7d}")

            if branches:
                lines.append("- **Active Branches:** " + ", ".join(f"`{b['name']}` ({b['commits']})" for b in branches[:4]))

            if commits:
                lines.append("\n#### Recent Commits:")
                for c in commits[:6]:
                    lines.append(
                        f"- `{c['sha']}` by **{c['author']}**: {c['message'].splitlines()[0][:70]} "
                        f"(+{c['additions']}/-{c['deletions']})"
                    )

            hotspots = repo_data.get("top_modified_files", [])
            if hotspots:
                lines.append("\n#### Most Active Files:")
                for h in hotspots[:4]:
                    lines.append(f"- `{h['path']}` (modified {h['count']} times)")

            return "\n".join(lines)

        # Pull requests / review questions
        if any(w in msg_lower for w in ["pull request", " pr", "prs", "review", "merge", "branch"]):
            total_prs = repo_data.get("total_prs", 0)
            open_prs = repo_data.get("open_prs", 0)
            merged_prs = repo_data.get("merged_prs", 0)
            recent_prs = repo_data.get("recent_prs", [])

            lines = [f"### 🔀 Pull Requests for **{project.name}**\n"]
            lines.append(f"- **Total PRs:** {total_prs} | **Open:** {open_prs} | **Merged:** {merged_prs}")

            if recent_prs:
                lines.append("\n#### Recent Pull Requests:")
                for pr in recent_prs[:6]:
                    status_badge = "🟢 OPEN" if pr["state"] == "open" else "🟣 MERGED" if pr["state"] == "merged" else "🔴 CLOSED"
                    lines.append(
                        f"- **PR #{pr['number']}** [{status_badge}]: {pr['title']} "
                        f"(Author: **{pr['author']}**, Target: `{pr['base_branch']}`, Reviews: {pr['review_count']})"
                    )
            return "\n".join(lines)

        # Issues / sprint risk / blockers questions
        if any(w in msg_lower for w in ["issue", "sprint", "risk", "block", "jira", "bug", "task"]):
            total_issues = sprint_data.get("total_issues", 0)
            open_issues = sprint_data.get("open_issues", 0)
            blockers = sprint_data.get("blockers", [])
            priorities = sprint_data.get("priority_breakdown", [])
            statuses = sprint_data.get("status_breakdown", [])

            lines = [f"### 📋 Sprint & Issue Status for **{project.name}**\n"]
            lines.append(f"- **Total Issues:** {total_issues} | **Open:** {open_issues} | **Closed:** {sprint_data.get('closed_issues', 0)}")

            if blockers:
                lines.append("\n#### 🚨 Potential Blockers & High Priority Items:")
                for b in blockers[:5]:
                    lines.append(f"- **`{b['key']}`** [{b['priority']}]: {b['summary']} (Status: `{b['status']}`, Assignee: {b['assignee'] or 'Unassigned'})")
            else:
                lines.append("\n- No critical blockers detected among open issues.")

            if priorities:
                lines.append("\n#### Priority Distribution:")
                for p in priorities:
                    lines.append(f"- **{p['priority']}**: {p['count']}")

            if statuses:
                lines.append("\n#### Workflow Statuses:")
                for s in statuses:
                    lines.append(f"- `{s['status']}`: {s['count']}")

            return "\n".join(lines)

        # Default overview
        lines = [f"### 📊 Project Intelligence Summary: **{project.name}**\n"]
        lines.append(f"- **GitHub Repository:** `{project.github_repo_full_name or 'Not linked'}`")
        lines.append(f"- **Jira Project Key:** `{project.jira_project_key or 'Not linked'}`")
        lines.append(f"- **Total Commits:** {repo_data.get('total_commits', 0)} ({repo_data.get('commits_last_7d', 0)} in last 7 days)")
        lines.append(f"- **Pull Requests:** {repo_data.get('open_prs', 0)} open, {repo_data.get('merged_prs', 0)} merged")
        lines.append(f"- **Issues:** {sprint_data.get('open_issues', 0)} open, {sprint_data.get('blockers_count', 0)} high-priority blockers")
        lines.append(f"- **Knowledge Graph:** {graph_data.get('total_nodes', 0)} nodes, {graph_data.get('total_relationships', 0)} relationships")

        if graph_data.get("issue_references"):
            lines.append(f"- **Graph Cross-links:** {len(graph_data['issue_references'])} commit-to-issue links identified")

        lines.append("\n*Feel free to ask for deep dives into developers, recent commits, blockers, or knowledge graph connections!*")
        return "\n".join(lines)

    async def _answer_workspace_wide(
        self,
        projects: list[Project],
        user_msg: str,
    ) -> CopilotChatResponse:
        """Answer queries across all projects in the workspace."""
        lines = [f"### 🏢 Workspace Projects Overview ({len(projects)} Projects)\n"]
        lines.append("Here is a summary of all projects in this workspace:\n")

        for p in projects:
            commit_count = await self.db.scalar(
                select(func.count()).where(Commit.project_id == p.id)
            ) or 0
            pr_count = await self.db.scalar(
                select(func.count()).where(PullRequest.project_id == p.id)
            ) or 0
            issue_count = await self.db.scalar(
                select(func.count()).where(Issue.project_id == p.id)
            ) or 0
            sync_state = "🟢 Synced" if p.synced_at else "⚪ Not Synced"
            lines.append(f"#### **{p.name}** ({sync_state})")
            lines.append(f"- **GitHub:** `{p.github_repo_full_name or 'N/A'}` | **Jira:** `{p.jira_project_key or 'N/A'}`")
            lines.append(f"- **Commits:** {commit_count} | **PRs:** {pr_count} | **Issues:** {issue_count}\n")

        lines.append("Select a specific project from the dropdown above or mention its name to inspect its Knowledge Graph and detailed telemetry!")

        followups = [
            f"What is in the knowledge graph for {projects[0].name}?",
            f"Who are the top contributors on {projects[0].name}?",
            "Show recent commits across all projects",
        ]

        return CopilotChatResponse(
            answer="\n".join(lines),
            project_id=None,
            project_name="All Projects",
            graph_available=True,
            evidence=[
                CopilotEvidence(
                    type="project",
                    id=str(p.id),
                    title=f"Project: {p.name}",
                    detail=f"Repo: {p.github_repo_full_name or 'None'}, Jira: {p.jira_project_key or 'None'}",
                )
                for p in projects[:4]
            ],
            suggested_followups=followups,
        )

    def _generate_followups(
        self,
        query: str,
        repo_data: dict[str, Any],
        sprint_data: dict[str, Any],
        graph_data: dict[str, Any],
    ) -> list[str]:
        """Generate relevant, context-aware follow-up prompts."""
        q = query.lower()
        followups = []

        if "graph" in q or "node" in q:
            followups.append("Which files are the biggest modification hotspots in the graph?")
            followups.append("Show the developer collaboration network")
            followups.append("What issues are linked to recent commits?")
        elif "commit" in q or "change" in q:
            followups.append("Who are the top contributors by commit volume?")
            followups.append("What pull requests are currently open?")
            followups.append("How are these commits represented in the knowledge graph?")
        elif "developer" in q or "who" in q:
            followups.append("Which developers have the highest sprint workload?")
            followups.append("Show recent commits authored by the team")
            followups.append("What modules does the team collaborate on?")
        elif "issue" in q or "sprint" in q or "risk" in q:
            followups.append("Show commit-to-issue references in the knowledge graph")
            followups.append("Which developers are assigned to high-priority issues?")
            followups.append("What is the status of open pull requests?")
        else:
            followups.append("What is in this project's knowledge graph?")
            followups.append("Who are the top contributors?")
            followups.append("Are there any sprint blockers or high-priority risks?")

        return followups[:3]
