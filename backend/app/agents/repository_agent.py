"""
Repository Agent — Analyzes GitHub commits, pull requests, files, and contributors.
"""

from datetime import datetime, timezone, timedelta
from typing import Any
import json
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, desc

from app.models.engineering import Project, Commit, PullRequest
from app.schemas.copilot import CopilotEvidence
from app.core.logging import get_logger

logger = get_logger(__name__)


class RepositoryAgent:
    """Specialized agent for repository telemetry and Git activity reasoning."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_repository_summary(self, project_id: str) -> dict[str, Any]:
        """Fetch high-level repository stats, top contributors, and recent activity."""
        # Project info
        p_res = await self.db.execute(select(Project).where(Project.id == project_id))
        project = p_res.scalar_one_or_none()
        if not project:
            return {}

        # Commits total
        commit_count = await self.db.scalar(
            select(func.count()).where(Commit.project_id == project_id)
        ) or 0

        # Recent 7 days commits
        since_7d = datetime.now(timezone.utc) - timedelta(days=7)
        commits_7d = await self.db.scalar(
            select(func.count()).where(
                Commit.project_id == project_id,
                Commit.committed_at >= since_7d,
            )
        ) or 0

        # Top contributors
        contrib_res = await self.db.execute(
            select(Commit.author_name, Commit.author_email, func.count().label("commit_count"))
            .where(Commit.project_id == project_id)
            .group_by(Commit.author_name, Commit.author_email)
            .order_by(desc("commit_count"))
            .limit(10)
        )
        contributors = [
            {"name": row[0], "email": row[1], "commits": row[2]}
            for row in contrib_res.fetchall()
        ]

        # Recent commits (up to 15)
        recent_commits_res = await self.db.execute(
            select(Commit)
            .where(Commit.project_id == project_id)
            .order_by(desc(Commit.committed_at))
            .limit(15)
        )
        recent_commits = recent_commits_res.scalars().all()

        # PR stats
        pr_count = await self.db.scalar(
            select(func.count()).where(PullRequest.project_id == project_id)
        ) or 0
        open_prs_count = await self.db.scalar(
            select(func.count()).where(
                PullRequest.project_id == project_id,
                PullRequest.state == "open",
            )
        ) or 0
        merged_prs_count = await self.db.scalar(
            select(func.count()).where(
                PullRequest.project_id == project_id,
                PullRequest.state == "merged",
            )
        ) or 0

        # Recent PRs (up to 10)
        recent_prs_res = await self.db.execute(
            select(PullRequest)
            .where(PullRequest.project_id == project_id)
            .order_by(desc(PullRequest.created_at))
            .limit(10)
        )
        recent_prs = recent_prs_res.scalars().all()

        # Active branches from commits
        branches_res = await self.db.execute(
            select(Commit.branch, func.count().label("count"))
            .where(Commit.project_id == project_id, Commit.branch.isnot(None))
            .group_by(Commit.branch)
            .order_by(desc("count"))
            .limit(8)
        )
        active_branches = [{"name": row[0], "commits": row[1]} for row in branches_res.fetchall()]

        # File modification frequencies from changed_files
        file_counts: dict[str, int] = {}
        for c in recent_commits:
            if c.changed_files:
                try:
                    files = json.loads(c.changed_files)
                    if isinstance(files, list):
                        for f in files:
                            path = f if isinstance(f, str) else f.get("filename")
                            if path:
                                file_counts[path] = file_counts.get(path, 0) + 1
                except Exception:
                    pass
        top_files = sorted(file_counts.items(), key=lambda x: x[1], reverse=True)[:10]

        return {
            "project_name": project.name,
            "github_repo": project.github_repo_full_name,
            "synced_at": project.synced_at.isoformat() if project.synced_at else None,
            "total_commits": commit_count,
            "commits_last_7d": commits_7d,
            "contributors": contributors,
            "recent_commits": [
                {
                    "sha": c.sha[:7],
                    "full_sha": c.sha,
                    "message": c.message.strip(),
                    "author": c.author_name,
                    "email": c.author_email,
                    "branch": c.branch,
                    "committed_at": c.committed_at.isoformat() if c.committed_at else None,
                    "additions": c.additions,
                    "deletions": c.deletions,
                }
                for c in recent_commits
            ],
            "total_prs": pr_count,
            "open_prs": open_prs_count,
            "merged_prs": merged_prs_count,
            "recent_prs": [
                {
                    "number": pr.number,
                    "title": pr.title,
                    "state": pr.state,
                    "author": pr.author,
                    "base_branch": pr.base_branch,
                    "head_branch": pr.head_branch,
                    "created_at": pr.created_at.isoformat() if pr.created_at else None,
                    "merged_at": pr.merged_at.isoformat() if pr.merged_at else None,
                    "review_count": pr.review_count,
                }
                for pr in recent_prs
            ],
            "active_branches": active_branches,
            "top_modified_files": [{"path": f[0], "count": f[1]} for f in top_files],
        }

    def extract_evidence(self, summary: dict[str, Any]) -> list[CopilotEvidence]:
        """Extract structured evidence objects from repository summary."""
        evidence: list[CopilotEvidence] = []
        for c in summary.get("recent_commits", [])[:5]:
            evidence.append(
                CopilotEvidence(
                    type="commit",
                    id=c["full_sha"],
                    title=f"Commit {c['sha']}: {c['message'].splitlines()[0][:60]}",
                    detail=f"Author: {c['author']}, Changes: +{c['additions']}/-{c['deletions']}",
                )
            )
        for pr in summary.get("recent_prs", [])[:4]:
            evidence.append(
                CopilotEvidence(
                    type="pull_request",
                    id=str(pr["number"]),
                    title=f"PR #{pr['number']}: {pr['title']}",
                    detail=f"Status: {pr['state'].upper()}, Author: {pr['author']}, Target: {pr['base_branch']}",
                )
            )
        for f in summary.get("top_modified_files", [])[:3]:
            evidence.append(
                CopilotEvidence(
                    type="file",
                    id=f["path"],
                    title=f"Hotspot File: {f['path']}",
                    detail=f"Modified {f['count']} times in recent commits",
                )
            )
        for d in summary.get("contributors", [])[:3]:
            evidence.append(
                CopilotEvidence(
                    type="developer",
                    id=d["email"],
                    title=f"Contributor: {d['name']}",
                    detail=f"{d['commits']} commits authored",
                )
            )
        return evidence

