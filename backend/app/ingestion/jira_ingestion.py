from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ingestion.jira_client import JiraClient
from app.models.engineering import Issue, Project


def _parse_jira_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def _description_text(value: Any) -> str | None:
    if isinstance(value, str):
        return value[:10000] or None
    if isinstance(value, dict):
        text = value.get("text")
        nested = [_description_text(child) for child in value.get("content", [])]
        parts = ([text] if isinstance(text, str) else []) + [
            part for part in nested if part
        ]
        return "\n".join(parts)[:10000] or None
    if isinstance(value, list):
        parts = [_description_text(child) for child in value]
        return "\n".join(part for part in parts if part)[:10000] or None
    return None


class JiraIngestionService:
    def __init__(self, db: AsyncSession):
        self._db = db

    async def ingest(self, project: Project, client: JiraClient) -> int:
        if not project.jira_project_key:
            raise ValueError("No Jira project key is linked to this project.")

        raw_issues = await client.get_project_issues(project.jira_project_key)
        existing_result = await self._db.execute(
            select(Issue).where(
                Issue.project_id == project.id,
                Issue.source == "jira",
            )
        )
        existing = {
            issue.external_id: issue for issue in existing_result.scalars().all()
        }

        for raw_issue in raw_issues:
            fields = raw_issue.get("fields") or {}
            status = fields.get("status") or {}
            status_category = status.get("statusCategory") or {}
            priority = fields.get("priority") or {}
            issue_type = fields.get("issuetype") or {}
            assignee = fields.get("assignee") or {}
            reporter = fields.get("reporter") or {}
            resolution = fields.get("resolution")
            issue_id = str(raw_issue["id"])
            values = {
                "issue_key": raw_issue["key"],
                "summary": (fields.get("summary") or "")[:500],
                "description": _description_text(fields.get("description")),
                "status": (status.get("name") or "Unknown")[:80],
                "priority": (priority.get("name") or "")[:80] or None,
                "issue_type": (issue_type.get("name") or "")[:80] or None,
                "url": f"{client.site_url}/browse/{raw_issue['key']}",
                "assignee": assignee.get("displayName"),
                "reporter": reporter.get("displayName"),
                "created_at": _parse_jira_datetime(fields.get("created")),
                "updated_at": _parse_jira_datetime(fields.get("updated")),
                "is_closed": bool(resolution) or status_category.get("key") == "done",
            }
            issue = existing.get(issue_id)
            if issue:
                for key, value in values.items():
                    setattr(issue, key, value)
            else:
                self._db.add(
                    Issue(
                        project_id=project.id,
                        source="jira",
                        external_id=issue_id,
                        **values,
                    )
                )

        await self._db.flush()
        return len(raw_issues)
