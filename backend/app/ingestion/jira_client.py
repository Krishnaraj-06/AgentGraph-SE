import base64
from typing import Any

import httpx

_JIRA_ISSUE_FIELDS = (
    "summary,description,status,priority,issuetype,assignee,"
    "reporter,created,updated,resolution,parent,fixVersions,customfield_10020,customfield_10016"
)


class JiraClient:
    def __init__(
        self,
        site_url: str,
        email: str = "",
        api_token: str = "",
        public_mode: bool = False,
    ):
        self.site_url = site_url.rstrip("/")
        self.email = (email or "").strip()
        self.api_token = (api_token or "").strip()
        self.public_mode = bool(public_mode or not (self.email and self.api_token))
        self.api_version = "2" if self.public_mode else "3"

        headers = {"Accept": "application/json"}
        if self.email and self.api_token:
            credentials = base64.b64encode(f"{self.email}:{self.api_token}".encode()).decode()
            headers["Authorization"] = f"Basic {credentials}"

        self._http = httpx.AsyncClient(
            base_url=self.site_url,
            headers=headers,
            timeout=30,
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        response = await self._http.get(path, params=params)
        if response.status_code == 401:
            if self.public_mode:
                raise ValueError("This Jira endpoint does not allow anonymous read access.")
            raise ValueError("Jira rejected the account email or API token.")
        if response.status_code == 403:
            raise ValueError("Jira account does not have permission to read this project.")
        response.raise_for_status()
        return response.json()

    async def get_current_user(self) -> dict[str, Any]:
        if self.public_mode:
            info = await self._get(f"/rest/api/{self.api_version}/serverInfo")
            return {
                "displayName": info.get("serverTitle") or "Public Jira (Read-Only)",
                "publicMode": True,
                "version": info.get("version"),
            }
        return await self._get("/rest/api/3/myself")

    async def get_project(self, project_key: str) -> dict[str, Any]:
        return await self._get(f"/rest/api/{self.api_version}/project/{project_key}")

    async def _search_jql_page(
        self,
        jql: str,
        *,
        start_at: int = 0,
        max_results: int = 50,
        next_page_token: str | None = None,
    ) -> dict[str, Any]:
        if self.public_mode:
            return await self._get(
                "/rest/api/2/search",
                {
                    "jql": jql,
                    "startAt": start_at,
                    "maxResults": max_results,
                    "fields": _JIRA_ISSUE_FIELDS,
                },
            )
        params: dict[str, Any] = {
            "jql": jql,
            "maxResults": 100,
            "fields": _JIRA_ISSUE_FIELDS,
        }
        if next_page_token:
            params["nextPageToken"] = next_page_token
        return await self._get("/rest/api/3/search/jql", params)

    async def get_issues_by_keys(self, keys: list[str]) -> list[dict[str, Any]]:
        deduped = list(dict.fromkeys(k.strip().upper() for k in keys if k and k.strip()))[:60]
        if not deduped:
            return []

        found: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for idx in range(0, len(deduped), 30):
            batch = deduped[idx : idx + 30]
            jql = f"key in ({','.join(batch)})"
            try:
                page = await self._search_jql_page(jql, max_results=len(batch))
                for item in page.get("issues", []):
                    item_id = str(item.get("id") or item.get("key") or "")
                    if item_id and item_id not in seen_ids:
                        seen_ids.add(item_id)
                        found.append(item)
            except httpx.HTTPStatusError as exc:
                # One bogus/deleted ticket key inside a batch returns HTTP 400 on Jira v2 search;
                # fall back cleanly per-key so valid commit-referenced Jira tickets still sync.
                if exc.response.status_code not in (400, 404):
                    raise
                for single_key in batch[:20]:
                    try:
                        single = await self._get(
                            f"/rest/api/{self.api_version}/issue/{single_key}",
                            {"fields": _JIRA_ISSUE_FIELDS},
                        )
                        item_id = str(single.get("id") or single.get("key") or "")
                        if item_id and item_id not in seen_ids:
                            seen_ids.add(item_id)
                            found.append(single)
                    except httpx.HTTPStatusError:
                        continue
        return found

    async def get_project_issues(
        self,
        project_key: str,
        reference_keys: list[str] | None = None,
        max_public_issues: int = 200,
    ) -> list[dict[str, Any]]:
        issues: list[dict[str, Any]] = []
        seen_keys: set[str] = set()
        jql = f'project = "{project_key}" ORDER BY updated DESC'

        if self.public_mode:
            start_at = 0
            while len(issues) < max_public_issues:
                batch_limit = min(50, max_public_issues - len(issues))
                page = await self._search_jql_page(
                    jql,
                    start_at=start_at,
                    max_results=batch_limit,
                )
                batch = page.get("issues", [])
                if not batch:
                    break
                for item in batch:
                    key = str(item.get("key") or "").upper()
                    if key:
                        seen_keys.add(key)
                    issues.append(item)
                start_at += len(batch)
                total = page.get("total")
                if total is not None and start_at >= int(total):
                    break
        else:
            next_page_token: str | None = None
            while True:
                page = await self._search_jql_page(
                    jql,
                    next_page_token=next_page_token,
                )
                for item in page.get("issues", []):
                    key = str(item.get("key") or "").upper()
                    if key:
                        seen_keys.add(key)
                    issues.append(item)
                next_page_token = page.get("nextPageToken")
                if not next_page_token:
                    break

        if reference_keys:
            missing = [
                k.strip().upper()
                for k in reference_keys
                if k and k.strip().upper() not in seen_keys
            ]
            if missing:
                extra = await self.get_issues_by_keys(missing)
                for item in extra:
                    key = str(item.get("key") or "").upper()
                    if key and key not in seen_keys:
                        seen_keys.add(key)
                        issues.append(item)
        return issues

