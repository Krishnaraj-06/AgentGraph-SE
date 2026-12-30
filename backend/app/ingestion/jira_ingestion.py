import inspect
import re
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ingestion.jira_client import JiraClient
from app.models.engineering import Commit, Issue, Project, PullRequest


def _parse_jira_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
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


def _extract_sprint_name(fields: dict[str, Any]) -> str | None:
    sprint_val = fields.get("sprint")
    if isinstance(sprint_val, dict) and sprint_val.get("name"):
        return str(sprint_val["name"])[:200]
    raw_cf = fields.get("customfield_10020")
    if isinstance(raw_cf, list) and raw_cf:
        # Prefer active sprint first, otherwise most recent entry with a name
        for item in raw_cf:
            if isinstance(item, dict) and str(item.get("state", "")).lower() == "active" and item.get("name"):
                return str(item["name"])[:200]
        for item in reversed(raw_cf):
            if isinstance(item, dict) and item.get("name"):
                return str(item["name"])[:200]
            if isinstance(item, str) and "name=" in item:
                for part in item.split(","):
                    if part.startswith("name="):
                        return part.split("=", 1)[1][:200]
    fix_versions = fields.get("fixVersions")
    if isinstance(fix_versions, list) and fix_versions:
        for version in fix_versions:
            if isinstance(version, dict) and not version.get("released") and version.get("name"):
                return f"Release {version['name']}"[:200]
        for version in reversed(fix_versions):
            if isinstance(version, dict) and version.get("name"):
                return f"Release {version['name']}"[:200]
    return None


def _extract_epic(fields: dict[str, Any]) -> tuple[str | None, str | None]:
    parent = fields.get("parent")
    if isinstance(parent, dict) and parent.get("key"):
        p_fields = parent.get("fields") or {}
        return str(parent["key"])[:120], (str(p_fields.get("summary") or "")[:500] or None)
    epic = fields.get("epic")
    if isinstance(epic, dict) and epic.get("key"):
        return str(epic["key"])[:120], (str(epic.get("summary") or epic.get("name") or "")[:500] or None)
    return None, None


async def _extract_referenced_jira_keys(
    db: AsyncSession, project_id: Any, jira_project_key: str
) -> list[str]:
    key_prefix = jira_project_key.strip().upper()
    if not key_prefix:
        return []
    pattern = re.compile(rf"\b({re.escape(key_prefix)}-\d{{1,7}})\b", re.IGNORECASE)
    found: list[str] = []
    seen: set[str] = set()

    def _collect(text: Any) -> None:
        if not isinstance(text, str) or not text:
            return
        for match in pattern.findall(text):
            upper = match.upper()
            if upper not in seen:
                seen.add(upper)
                found.append(upper)

    commit_res = await db.execute(
        select(Commit.message)
        .where(Commit.project_id == project_id)
        .order_by(Commit.committed_at.desc())
        .limit(250)
    )
    scalars_fn = getattr(commit_res, "scalars", None)
    if callable(scalars_fn):
        for msg in scalars_fn().all():
            _collect(msg)

    pr_title_res = await db.execute(
        select(PullRequest.title)
        .where(PullRequest.project_id == project_id)
        .order_by(PullRequest.created_at.desc())
        .limit(120)
    )
    scalars_fn = getattr(pr_title_res, "scalars", None)
    if callable(scalars_fn):
        for title in scalars_fn().all():
            _collect(title)

    pr_body_res = await db.execute(
        select(PullRequest.body)
        .where(PullRequest.project_id == project_id)
        .order_by(PullRequest.created_at.desc())
        .limit(120)
    )
    scalars_fn = getattr(pr_body_res, "scalars", None)
    if callable(scalars_fn):
        for body in scalars_fn().all():
            _collect(body)

    return found[:60]


class JiraIngestionService:
    def __init__(self, db: AsyncSession):
        self._db = db

    async def ingest(self, project: Project, client: JiraClient) -> int:
        if not project.jira_project_key:
            raise ValueError("No Jira project key is linked to this project.")

        referenced_keys = await _extract_referenced_jira_keys(
            self._db, project.id, project.jira_project_key
        )
        params = inspect.signature(client.get_project_issues).parameters
        if "reference_keys" in params:
            raw_issues = await client.get_project_issues(
                project.jira_project_key,
                reference_keys=referenced_keys,
            )
        else:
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
            sprint_name = _extract_sprint_name(fields)
            epic_key, epic_summary = _extract_epic(fields)
            raw_points = fields.get("customfield_10016")
            if raw_points is None:
                raw_points = fields.get("story_points")
            try:
                story_points = float(raw_points) if raw_points is not None else None
            except (TypeError, ValueError):
                story_points = None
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
                "sprint_name": sprint_name,
                "epic_key": epic_key,
                "epic_summary": epic_summary,
                "story_points": story_points,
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
