"""
Sprint Agent — Analyzes Jira and GitHub issues, sprint progress, and task blockers.
"""

from typing import Any
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, desc

from app.models.engineering import Project, Issue
from app.schemas.copilot import CopilotEvidence
from app.core.logging import get_logger

logger = get_logger(__name__)


class SprintAgent:
    """Specialized agent for issue tracking, Jira workflows, and sprint risk reasoning."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_sprint_summary(self, project_id: str) -> dict[str, Any]:
        """Fetch issue counts, priorities, statuses, blockers, and assignee load."""
        p_res = await self.db.execute(select(Project).where(Project.id == project_id))
        project = p_res.scalar_one_or_none()
        if not project:
            return {}

        total_issues = await self.db.scalar(
            select(func.count()).where(Issue.project_id == project_id)
        ) or 0

        open_issues_count = await self.db.scalar(
            select(func.count()).where(
                Issue.project_id == project_id,
                Issue.is_closed.is_(False),
            )
        ) or 0

        closed_issues_count = await self.db.scalar(
            select(func.count()).where(
                Issue.project_id == project_id,
                Issue.is_closed.is_(True),
            )
        ) or 0

        # Breakdown by status
        status_res = await self.db.execute(
            select(Issue.status, func.count().label("count"))
            .where(Issue.project_id == project_id)
            .group_by(Issue.status)
            .order_by(desc("count"))
        )
        status_breakdown = [{"status": row[0], "count": row[1]} for row in status_res.fetchall()]

        # Breakdown by priority
        priority_res = await self.db.execute(
            select(Issue.priority, func.count().label("count"))
            .where(Issue.project_id == project_id, Issue.priority.isnot(None))
            .group_by(Issue.priority)
            .order_by(desc("count"))
        )
        priority_breakdown = [{"priority": row[0], "count": row[1]} for row in priority_res.fetchall()]

        # Breakdown by source (github vs jira)
        source_res = await self.db.execute(
            select(Issue.source, func.count().label("count"))
            .where(Issue.project_id == project_id)
            .group_by(Issue.source)
        )
        source_breakdown = [{"source": row[0], "count": row[1]} for row in source_res.fetchall()]

        # High priority or blocking open issues
        high_priority_keywords = ["high", "highest", "blocker", "critical", "urgent"]
        urgent_issues_res = await self.db.execute(
            select(Issue)
            .where(
                Issue.project_id == project_id,
                Issue.is_closed.is_(False),
            )
            .order_by(desc(Issue.updated_at))
            .limit(20)
        )
        all_open_issues = urgent_issues_res.scalars().all()
        blockers = [
            i for i in all_open_issues
            if (i.priority and i.priority.lower() in high_priority_keywords)
            or ("block" in i.summary.lower())
        ]

        # Assignee distribution
        assignee_res = await self.db.execute(
            select(Issue.assignee, func.count().label("count"))
            .where(
                Issue.project_id == project_id,
                Issue.is_closed.is_(False),
                Issue.assignee.isnot(None),
            )
            .group_by(Issue.assignee)
            .order_by(desc("count"))
            .limit(8)
        )
        assignee_distribution = [{"assignee": row[0], "open_issues": row[1]} for row in assignee_res.fetchall()]

        # Recent issues sample
        sample_issues = [
            {
                "id": str(i.id),
                "key": i.issue_key,
                "summary": i.summary,
                "status": i.status,
                "priority": i.priority or "Normal",
                "assignee": i.assignee or "Unassigned",
                "source": i.source,
                "is_closed": i.is_closed,
            }
            for i in all_open_issues[:10]
        ]

        return {
            "jira_project_key": project.jira_project_key,
            "total_issues": total_issues,
            "open_issues": open_issues_count,
            "closed_issues": closed_issues_count,
            "status_breakdown": status_breakdown,
            "priority_breakdown": priority_breakdown,
            "source_breakdown": source_breakdown,
            "blockers_count": len(blockers),
            "blockers": [
                {
                    "key": b.issue_key,
                    "summary": b.summary,
                    "priority": b.priority,
                    "status": b.status,
                    "assignee": b.assignee,
                }
                for b in blockers[:5]
            ],
            "assignee_distribution": assignee_distribution,
            "sample_open_issues": sample_issues,
        }

    def extract_evidence(self, summary: dict[str, Any]) -> list[CopilotEvidence]:
        """Extract structured evidence from sprint summary."""
        evidence: list[CopilotEvidence] = []
        for b in summary.get("blockers", []):
            evidence.append(
                CopilotEvidence(
                    type="issue",
                    id=b["key"],
                    title=f"Blocker {b['key']}: {b['summary']}",
                    detail=f"Priority: {b['priority']}, Status: {b['status']}, Assignee: {b['assignee'] or 'Unassigned'}",
                )
            )
        for issue in summary.get("sample_open_issues", [])[:4]:
            if not any(e.id == issue["key"] for e in evidence):
                evidence.append(
                    CopilotEvidence(
                        type="issue",
                        id=issue["key"],
                        title=f"Issue {issue['key']}: {issue['summary']}",
                        detail=f"Status: {issue['status']}, Priority: {issue['priority']}, Assignee: {issue['assignee']}",
                    )
                )
        return evidence

