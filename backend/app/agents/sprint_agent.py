"""
Sprint Agent — Analyzes Jira and GitHub issues, sprint progress, and task blockers.
"""

from collections import Counter
from typing import Any
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.models.engineering import Issue, JiraIssue, Project
from app.schemas.copilot import CopilotEvidence

logger = get_logger(__name__)

HIGH_PRIORITY_KEYWORDS = {"high", "highest", "blocker", "critical", "urgent"}
DONE_STATUSES = {"done", "closed", "resolved", "completed"}


class SprintAgent:
    """Specialized agent for issue tracking, Jira workflows, and sprint risk reasoning."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_sprint_summary(self, project_id: str) -> dict[str, Any]:
        """Fetch complete issue counts (open & closed), priorities, blockers, and Jira sprint details."""
        p_res = await self.db.execute(select(Project).where(Project.id == project_id))
        project = p_res.scalar_one_or_none()
        if not project:
            return {}

        issues_res = await self.db.execute(
            select(Issue)
            .where(Issue.project_id == project_id)
            .order_by(Issue.updated_at.desc())
        )
        raw_issues = list(issues_res.scalars().all())

        jira_res = await self.db.execute(
            select(JiraIssue)
            .where(JiraIssue.project_id == project_id)
            .order_by(JiraIssue.updated_at.desc())
        )
        raw_jira = list(jira_res.scalars().all())

        merged_by_key: dict[str, dict[str, Any]] = {}
        for i in raw_issues:
            ukey = i.issue_key.strip().upper()
            merged_by_key[ukey] = {
                "id": str(i.id),
                "key": i.issue_key,
                "summary": i.summary,
                "description": (i.description or "").strip() or None,
                "status": i.status,
                "priority": i.priority or "Normal",
                "issue_type": i.issue_type,
                "assignee": i.assignee or "Unassigned",
                "reporter": i.reporter,
                "source": i.source,
                "is_closed": bool(i.is_closed),
                "url": i.url,
                "sprint_name": None,
                "story_points": None,
            }

        sprints: Counter[str] = Counter()
        story_points_total = 0.0
        for ji in raw_jira:
            ukey = ji.issue_key.strip().upper()
            if ji.sprint_name:
                sprints[ji.sprint_name] += 1
            if ji.story_points:
                story_points_total += float(ji.story_points)

            existing = merged_by_key.get(ukey)
            if existing is not None:
                if ji.sprint_name:
                    existing["sprint_name"] = ji.sprint_name
                if ji.story_points is not None:
                    existing["story_points"] = ji.story_points
                if not existing["description"] and ji.description:
                    existing["description"] = ji.description.strip()
                continue

            is_closed = (ji.status or "").strip().lower() in DONE_STATUSES
            merged_by_key[ukey] = {
                "id": str(ji.id),
                "key": ji.issue_key,
                "summary": ji.summary,
                "description": (ji.description or "").strip() or None,
                "status": ji.status,
                "priority": ji.priority or "Normal",
                "issue_type": ji.issue_type,
                "assignee": ji.assignee or "Unassigned",
                "reporter": ji.reporter,
                "source": "jira",
                "is_closed": is_closed,
                "url": None,
                "sprint_name": ji.sprint_name,
                "story_points": ji.story_points,
            }

        all_issues = list(merged_by_key.values())
        open_issues_list = [i for i in all_issues if not i["is_closed"]]
        closed_issues_list = [i for i in all_issues if i["is_closed"]]

        status_counts = Counter(i["status"] for i in all_issues if i["status"])
        priority_counts = Counter(
            i["priority"] for i in all_issues if i.get("priority") and i["priority"] != "Normal"
        )
        source_counts = Counter(i["source"] for i in all_issues if i.get("source"))
        assignee_counts = Counter(
            i["assignee"]
            for i in open_issues_list
            if i.get("assignee") and i["assignee"] != "Unassigned"
        )

        blockers = [
            i
            for i in open_issues_list
            if (i.get("priority") or "").lower() in HIGH_PRIORITY_KEYWORDS
            or "block" in (i.get("summary") or "").lower()
            or "security" in (i.get("summary") or "").lower()
        ]

        return {
            "jira_project_key": project.jira_project_key,
            "total_issues": len(all_issues),
            "open_issues": len(open_issues_list),
            "closed_issues": len(closed_issues_list),
            "status_breakdown": [
                {"status": s, "count": cnt} for s, cnt in status_counts.most_common()
            ],
            "priority_breakdown": [
                {"priority": p, "count": cnt} for p, cnt in priority_counts.most_common()
            ],
            "source_breakdown": [
                {"source": src, "count": cnt} for src, cnt in source_counts.most_common()
            ],
            "blockers_count": len(blockers),
            "blockers": [
                {
                    "key": b["key"],
                    "summary": b["summary"],
                    "priority": b["priority"],
                    "status": b["status"],
                    "assignee": b["assignee"] if b["assignee"] != "Unassigned" else None,
                }
                for b in blockers[:8]
            ],
            "assignee_distribution": [
                {"assignee": a, "open_issues": cnt}
                for a, cnt in assignee_counts.most_common(10)
            ],
            "sprints": [{"name": sp, "issues": cnt} for sp, cnt in sprints.most_common(8)],
            "story_points_total": story_points_total,
            "sample_open_issues": open_issues_list[:12],
            "sample_closed_issues": closed_issues_list[:10],
            "all_issues": all_issues,
        }

    def extract_evidence(self, summary: dict[str, Any]) -> list[CopilotEvidence]:
        """Extract structured evidence from sprint summary."""
        evidence: list[CopilotEvidence] = []
        for b in summary.get("blockers", [])[:4]:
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
