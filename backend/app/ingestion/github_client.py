import asyncio
from datetime import datetime
from typing import Any

import httpx

from app.core.logging import get_logger

logger = get_logger(__name__)

GITHUB_API = "https://api.github.com"
HEADERS = {
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
    "User-Agent": "AgentGraph-SE",
}


class GitHubRateLimitError(ValueError):
    """Raised when GitHub API rate limit is hit or remaining quota is too low."""

    def __init__(self, message: str, reset_at: int | None = None, remaining: int | None = None):
        super().__init__(message)
        self.reset_at = reset_at
        self.remaining = remaining


class GitHubClient:
    def __init__(self, token: str | None = None):
        clean_token = (token or "").strip()
        self._token = clean_token
        self.authenticated = bool(clean_token)
        self.default_max_pages = 50 if self.authenticated else 3
        self.rate_limit_limit: int | None = None
        self.rate_limit_remaining: int | None = None
        self.rate_limit_reset: int | None = None
        req_headers = dict(HEADERS)
        if clean_token:
            req_headers["Authorization"] = f"Bearer {clean_token}"
        self._http = httpx.AsyncClient(
            base_url=GITHUB_API,
            headers=req_headers,
            timeout=30,
        )

    def _update_rate_limit(self, headers: httpx.Headers) -> None:
        limit = headers.get("X-RateLimit-Limit")
        remaining = headers.get("X-RateLimit-Remaining")
        reset = headers.get("X-RateLimit-Reset")
        if limit is not None and limit.isdigit():
            self.rate_limit_limit = int(limit)
        if remaining is not None and remaining.isdigit():
            self.rate_limit_remaining = int(remaining)
        if reset is not None and reset.isdigit():
            self.rate_limit_reset = int(reset)

    async def close(self):
        await self._http.aclose()

    async def _request_json_and_headers(self, path: str, params: dict | None = None) -> tuple[Any, httpx.Headers]:
        r = await self._http.get(path, params=params)
        self._update_rate_limit(r.headers)
        if r.status_code == 401:
            raise ValueError("Invalid GitHub token")
        if r.status_code in (403, 429):
            retry_after = r.headers.get("Retry-After")
            if retry_after and retry_after.isdigit() and int(retry_after) <= 5:
                await asyncio.sleep(int(retry_after))
                r = await self._http.get(path, params=params)
                self._update_rate_limit(r.headers)
            if r.status_code in (403, 429):
                reset_hdr = r.headers.get("X-RateLimit-Reset")
                reset_at = int(reset_hdr) if reset_hdr and reset_hdr.isdigit() else self.rate_limit_reset
                remaining_hdr = r.headers.get("X-RateLimit-Remaining")
                remaining = (
                int(remaining_hdr)
                if remaining_hdr and remaining_hdr.isdigit()
                else self.rate_limit_remaining
            )
                if r.status_code == 429 or remaining == 0 or "rate limit" in r.text.lower():
                    hint = (
                        ""
                        if self.authenticated
                        else " Connect a GitHub token in Settings for 5,000 req/hr."
                    )
                    raise GitHubRateLimitError(
                        f"GitHub rate limit exceeded. Resets at {reset_at}.{hint}",
                        reset_at=reset_at,
                        remaining=remaining,
                    )
                raise ValueError(f"GitHub access forbidden for {path}")
        if r.status_code == 404:
            hint = (
                ""
                if self.authenticated
                else " (if private, connect a GitHub token in Settings)"
            )
            raise ValueError(f"Repository not found: {path}{hint}")
        if r.status_code == 409:
            # Empty repository — no commits yet
            return [], r.headers
        r.raise_for_status()
        return r.json(), r.headers

    async def _get(self, path: str, params: dict | None = None) -> Any:
        data, _ = await self._request_json_and_headers(path, params=params)
        return data

    @staticmethod
    def _parse_last_page(link_header: str | None) -> int | None:
        if not link_header:
            return None
        import re
        match = re.search(r'[?&]page=(\d+)[^>]*>;\s*rel="last"', link_header)
        return int(match.group(1)) if match else None

    async def _get_paginated(self, path: str, params: dict | None = None, max_pages: int | None = None) -> list:
        limit = self.default_max_pages if max_pages is None else max_pages
        if limit <= 0:
            return []
        base_params = {**(params or {}), "per_page": 100}
        first_data, first_headers = await self._request_json_and_headers(path, params={**base_params, "page": 1})
        if not first_data:
            return []
        results = list(first_data)
        if len(first_data) < 100 or limit == 1:
            return results

        last_page = self._parse_last_page(first_headers.get("link"))
        if last_page and last_page > 1:
            target_last = min(last_page, limit)
            sem = asyncio.Semaphore(6)

            async def fetch_page(page_num: int) -> list:
                async with sem:
                    chunk = await self._get(path, params={**base_params, "page": page_num})
                    return list(chunk) if isinstance(chunk, list) else []

            pages_data = await asyncio.gather(*(fetch_page(pg) for pg in range(2, target_last + 1)))
            for chunk in pages_data:
                results.extend(chunk)
            return results

        for page_num in range(2, limit + 1):
            data = await self._get(path, params={**base_params, "page": page_num})
            if not data:
                break
            results.extend(data)
            if len(data) < 100:
                break
        return results

    async def get_authenticated_user(self) -> dict:
        return await self._get("/user")

    async def list_repos(self) -> list[dict]:
        """List all repos accessible to the token (user + org)."""
        return await self._get_paginated("/user/repos", {"type": "all", "sort": "updated"})

    async def get_repo(self, full_name: str) -> dict:
        return await self._get(f"/repos/{full_name}")

    async def get_repo_languages(self, full_name: str) -> dict[str, int]:
        try:
            data = await self._get(f"/repos/{full_name}/languages")
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    async def get_repo_readme(self, full_name: str, max_chars: int = 2400) -> str | None:
        try:
            import base64
            data = await self._get(f"/repos/{full_name}/readme")
            if isinstance(data, dict) and data.get("content"):
                raw = base64.b64decode(data["content"]).decode("utf-8", errors="ignore")
                cleaned = " ".join(
                    line.strip()
                    for line in raw.splitlines()
                    if line.strip() and not line.strip().startswith("![")
                )
                return cleaned[:max_chars] if cleaned else None
        except Exception:
            return None
        return None

    async def get_commits(self, full_name: str, branch: str = "HEAD", since: datetime | None = None) -> list[dict]:
        params: dict = {"per_page": 100}
        if branch and branch != "HEAD":
            params["sha"] = branch
        if since:
            params["since"] = since.isoformat()
        return await self._get_paginated(f"/repos/{full_name}/commits", params)

    async def get_pull_requests_graphql(self, full_name: str, max_pages: int = 35) -> list[dict] | None:
        """
        Fetch pull requests with embedded review counts and commit SHAs via GraphQL.
        Returns None if unauthenticated or if GraphQL falls back, allowing REST fallback.
        """
        if not self.authenticated or "/" not in full_name:
            return None
        owner, name = full_name.split("/", 1)
        query = """
        query($owner: String!, $name: String!, $cursor: String) {
          repository(owner: $owner, name: $name) {
            pullRequests(first: 60, after: $cursor, orderBy: {field: UPDATED_AT, direction: DESC}) {
              pageInfo { hasNextPage endCursor }
              nodes {
                number
                title
                body
                state
                merged
                mergedAt
                createdAt
                updatedAt
                baseRefName
                headRefName
                mergeCommit { oid }
                author { login }
                reviews { totalCount }
                commits(first: 50) { nodes { commit { oid } } }
              }
            }
          }
        }
        """
        prs: list[dict] = []
        cursor: str | None = None
        try:
            for _ in range(max_pages):
                r = await self._http.post(
                    "/graphql",
                    json={"query": query, "variables": {"owner": owner, "name": name, "cursor": cursor}},
                )
                self._update_rate_limit(r.headers)
                if r.status_code != 200:
                    return None
                payload = r.json()
                if payload.get("errors"):
                    return None
                repo_node = (payload.get("data") or {}).get("repository") or {}
                conn = repo_node.get("pullRequests") or {}
                for node in conn.get("nodes") or []:
                    if not node:
                        continue
                    g_state = str(node.get("state") or "OPEN").lower()
                    if g_state == "merged" or node.get("mergedAt"):
                        rest_state = "closed"
                    else:
                        rest_state = g_state
                    commit_nodes = ((node.get("commits") or {}).get("nodes") or [])
                    commit_shas = [
                        (cn.get("commit") or {}).get("oid")
                        for cn in commit_nodes
                        if cn and (cn.get("commit") or {}).get("oid")
                    ]
                    prs.append(
                        {
                            "number": node["number"],
                            "title": node.get("title") or "",
                            "body": node.get("body") or "",
                            "state": rest_state,
                            "merged_at": node.get("mergedAt"),
                            "created_at": node.get("createdAt"),
                            "updated_at": node.get("updatedAt"),
                            "user": {"login": (node.get("author") or {}).get("login") or "unknown"},
                            "base": {"ref": node.get("baseRefName") or ""},
                            "head": {"ref": node.get("headRefName") or ""},
                            "merge_commit_sha": (node.get("mergeCommit") or {}).get("oid"),
                            "_graphql_reviews_count": int(((node.get("reviews") or {}).get("totalCount")) or 0),
                            "_graphql_commit_shas": commit_shas,
                        }
                    )
                page_info = conn.get("pageInfo") or {}
                if not page_info.get("hasNextPage") or not page_info.get("endCursor"):
                    break
                cursor = page_info["endCursor"]
            return prs
        except Exception:
            return None

    async def get_commit_detail(self, full_name: str, sha: str) -> dict:
        return await self._get(f"/repos/{full_name}/commits/{sha}")

    async def get_pull_requests(self, full_name: str, state: str = "all") -> list[dict]:
        return await self._get_paginated(f"/repos/{full_name}/pulls", {"state": state, "sort": "updated"})

    async def get_issues(self, full_name: str, state: str = "all") -> list[dict]:
        issues = await self._get_paginated(
            f"/repos/{full_name}/issues",
            {"state": state, "sort": "updated", "direction": "desc"},
        )
        return [issue for issue in issues if "pull_request" not in issue]

    async def get_pr_reviews(self, full_name: str, pr_number: int) -> list[dict]:
        return await self._get(f"/repos/{full_name}/pulls/{pr_number}/reviews")

    async def get_pr_commits(self, full_name: str, pr_number: int) -> list[dict]:
        return await self._get_paginated(f"/repos/{full_name}/pulls/{pr_number}/commits")

    async def get_branches(self, full_name: str) -> list[dict]:
        return await self._get_paginated(f"/repos/{full_name}/branches")

    async def get_branch(self, full_name: str, branch: str) -> dict:
        return await self._get(f"/repos/{full_name}/branches/{branch}")

    async def compare_branches(self, full_name: str, base: str, head: str) -> dict:
        return await self._get(f"/repos/{full_name}/compare/{base}...{head}")

    async def get_branch_protection_status(self, full_name: str, branch: str) -> dict:
        """
        Inspect classic branch protection without raising on expected 403/404 status codes.
        Returns {"status": "protected" | "unprotected" | "forbidden" | "error", ...}.
        """
        r = await self._http.get(f"/repos/{full_name}/branches/{branch}/protection")
        self._update_rate_limit(r.headers)
        if r.status_code == 200:
            return {"status": "protected", "data": r.json()}
        if r.status_code == 404:
            return {"status": "unprotected"}
        if r.status_code == 403:
            return {"status": "forbidden", "detail": r.json().get("message", "Forbidden")}
        if r.status_code == 401:
            return {"status": "error", "detail": "Invalid GitHub token"}
        return {"status": "error", "detail": f"HTTP {r.status_code}"}

    async def get_branch_rules_status(self, full_name: str, branch: str) -> dict:
        """
        Inspect repository rulesets applying to a branch.
        Returns {"status": "ok" | "forbidden" | "error", "rules": [...]}.
        """
        r = await self._http.get(f"/repos/{full_name}/rules/branches/{branch}")
        self._update_rate_limit(r.headers)
        if r.status_code == 200:
            data = r.json()
            return {"status": "ok", "rules": data if isinstance(data, list) else []}
        if r.status_code == 403:
            return {"status": "forbidden", "rules": []}
        if r.status_code == 404:
            return {"status": "ok", "rules": []}
        return {"status": "error", "rules": []}

    async def _handle_write_or_read_errors(
        self, r: httpx.Response, path: str, *, allow_404: bool = False
    ) -> None:
        self._update_rate_limit(r.headers)
        if r.status_code == 401:
            raise ValueError("Invalid or expired GitHub token.")
        if r.status_code in (403, 429):
            reset_hdr = r.headers.get("X-RateLimit-Reset")
            reset_at = int(reset_hdr) if reset_hdr and reset_hdr.isdigit() else self.rate_limit_reset
            remaining_hdr = r.headers.get("X-RateLimit-Remaining")
            remaining = (
                int(remaining_hdr)
                if remaining_hdr and remaining_hdr.isdigit()
                else self.rate_limit_remaining
            )
            if r.status_code == 429 or remaining == 0 or "rate limit" in r.text.lower():
                hint = (
                    ""
                    if self.authenticated
                    else " Connect a GitHub token in Settings for 5,000 req/hr."
                )
                raise GitHubRateLimitError(
                    f"GitHub rate limit exceeded. Resets at {reset_at}.{hint}",
                    reset_at=reset_at,
                    remaining=remaining,
                )
            msg = ""
            try:
                msg = (r.json() or {}).get("message") or ""
            except Exception:
                msg = ""
            raise ValueError(
                f"GitHub permission denied for {path}"
                + (f": {msg}" if msg else " (check token repo write scope or repository ownership).")
            )
        if r.status_code == 404:
            if allow_404:
                return
            hint = (
                ""
                if self.authenticated
                else " (if private, connect a GitHub token in Settings)"
            )
            raise ValueError(f"Repository or path not found: {path}{hint}")
        if r.status_code == 422:
            msg = ""
            try:
                msg = (r.json() or {}).get("message") or ""
            except Exception:
                msg = ""
            raise ValueError(f"GitHub rejected request ({path}): {msg or 'validation failed'}")
        r.raise_for_status()

    async def get_recent_commits_with_total(
        self, full_name: str, branch: str = "HEAD", per_page: int = 15
    ) -> list[dict]:
        params: dict[str, Any] = {"per_page": per_page, "page": 1}
        if branch and branch != "HEAD":
            params["sha"] = branch
        return await self._get(f"/repos/{full_name}/commits", params)

    async def get_file_content(
        self, full_name: str, file_path: str, ref: str | None = None
    ) -> dict[str, Any] | None:
        import base64

        clean_path = file_path.strip().lstrip("/")
        params = {"ref": ref} if ref else None
        r = await self._http.get(f"/repos/{full_name}/contents/{clean_path}", params=params)
        if r.status_code == 404:
            self._update_rate_limit(r.headers)
            return None
        await self._handle_write_or_read_errors(r, f"/repos/{full_name}/contents/{clean_path}")
        payload = r.json()
        if not isinstance(payload, dict):
            raise ValueError(f"Path '{clean_path}' is a directory, not a single file.")
        raw_content = payload.get("content") or ""
        decoded = ""
        if raw_content:
            decoded = base64.b64decode(raw_content.replace("\n", "")).decode("utf-8", errors="replace")
        return {
            "path": payload.get("path") or clean_path,
            "sha": payload.get("sha"),
            "content": decoded,
            "html_url": payload.get("html_url"),
        }

    async def create_branch(
        self, full_name: str, new_branch: str, from_branch: str
    ) -> dict[str, Any]:
        ref_data = await self._get(f"/repos/{full_name}/git/ref/heads/{from_branch}")
        base_sha = ((ref_data or {}).get("object") or {}).get("sha")
        if not base_sha:
            raise ValueError(f"Could not find base branch '{from_branch}' to branch from.")
        r = await self._http.post(
            f"/repos/{full_name}/git/refs",
            json={"ref": f"refs/heads/{new_branch}", "sha": base_sha},
        )
        if r.status_code == 422:
            # Branch may already exist cleanly
            existing = await self._http.get(f"/repos/{full_name}/git/ref/heads/{new_branch}")
            if existing.status_code == 200:
                return existing.json()
        await self._handle_write_or_read_errors(r, f"/repos/{full_name}/git/refs")
        return r.json()

    async def create_or_update_file(
        self,
        full_name: str,
        file_path: str,
        content_text: str,
        commit_message: str,
        branch: str,
        existing_sha: str | None = None,
    ) -> dict[str, Any]:
        import base64

        clean_path = file_path.strip().lstrip("/")
        sha_to_use = existing_sha
        if sha_to_use is None:
            current = await self.get_file_content(full_name, clean_path, ref=branch)
            if current and current.get("sha"):
                sha_to_use = str(current["sha"])

        body: dict[str, Any] = {
            "message": commit_message.strip(),
            "content": base64.b64encode(content_text.encode("utf-8")).decode("ascii"),
            "branch": branch.strip(),
        }
        if sha_to_use:
            body["sha"] = sha_to_use

        r = await self._http.put(f"/repos/{full_name}/contents/{clean_path}", json=body)
        await self._handle_write_or_read_errors(r, f"/repos/{full_name}/contents/{clean_path}")
        return r.json()

    async def create_pull_request(
        self,
        full_name: str,
        title: str,
        body: str,
        head: str,
        base: str,
    ) -> dict[str, Any]:
        r = await self._http.post(
            f"/repos/{full_name}/pulls",
            json={"title": title, "body": body, "head": head, "base": base},
        )
        await self._handle_write_or_read_errors(r, f"/repos/{full_name}/pulls")
        return r.json()

    async def get_contributors(self, full_name: str) -> list[dict]:
        return await self._get_paginated(f"/repos/{full_name}/contributors")

    async def get_releases(self, full_name: str) -> list[dict]:
        return await self._get_paginated(f"/repos/{full_name}/releases")
