import base64
from typing import Any

import httpx


class JiraClient:
    def __init__(self, site_url: str, email: str, api_token: str):
        self.site_url = site_url.rstrip("/")
        credentials = base64.b64encode(f"{email}:{api_token}".encode()).decode()
        self._http = httpx.AsyncClient(
            base_url=self.site_url,
            headers={
                "Accept": "application/json",
                "Authorization": f"Basic {credentials}",
            },
            timeout=30,
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        response = await self._http.get(path, params=params)
        if response.status_code == 401:
            raise ValueError("Jira rejected the account email or API token.")
        if response.status_code == 403:
            raise ValueError("Jira account does not have permission to read this project.")
        response.raise_for_status()
        return response.json()

    async def get_current_user(self) -> dict[str, Any]:
        return await self._get("/rest/api/3/myself")

    async def get_project(self, project_key: str) -> dict[str, Any]:
        return await self._get(f"/rest/api/3/project/{project_key}")

    async def get_project_issues(self, project_key: str) -> list[dict[str, Any]]:
        issues: list[dict[str, Any]] = []
        next_page_token: str | None = None
        while True:
            params: dict[str, Any] = {
                "jql": f'project = "{project_key}" ORDER BY updated DESC',
                "maxResults": 100,
                "fields": (
                    "summary,description,status,priority,issuetype,assignee,"
                    "reporter,created,updated,resolution"
                ),
            }
            if next_page_token:
                params["nextPageToken"] = next_page_token
            page = await self._get("/rest/api/3/search/jql", params)
            issues.extend(page.get("issues", []))
            next_page_token = page.get("nextPageToken")
            if not next_page_token:
                break
        return issues

