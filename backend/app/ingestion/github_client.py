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
}


class GitHubRateLimitError(ValueError):
    """Raised when GitHub API rate limit is hit or remaining quota is too low."""

    def __init__(self, message: str, reset_at: int | None = None, remaining: int | None = None):
        super().__init__(message)
        self.reset_at = reset_at
        self.remaining = remaining


class GitHubClient:
    def __init__(self, token: str):
        self._token = token
        self.rate_limit_limit: int | None = None
        self.rate_limit_remaining: int | None = None
        self.rate_limit_reset: int | None = None
        self._http = httpx.AsyncClient(
            base_url=GITHUB_API,
            headers={**HEADERS, "Authorization": f"Bearer {token}"},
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

    async def _get(self, path: str, params: dict | None = None) -> Any:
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
                remaining = int(remaining_hdr) if remaining_hdr and remaining_hdr.isdigit() else self.rate_limit_remaining
                if r.status_code == 429 or remaining == 0 or "rate limit" in r.text.lower():
                    raise GitHubRateLimitError(
                        f"GitHub rate limit exceeded. Resets at {reset_at}",
                        reset_at=reset_at,
                        remaining=remaining,
                    )
                raise ValueError(f"GitHub access forbidden for {path}")
        if r.status_code == 404:
            raise ValueError(f"Repository not found: {path}")
        if r.status_code == 409:
            # Empty repository — no commits yet
            return []
        r.raise_for_status()
        return r.json()

    async def _get_paginated(self, path: str, params: dict | None = None, max_pages: int = 50) -> list:
        results = []
        p = {**(params or {}), "per_page": 100, "page": 1}
        for _ in range(max_pages):
            data = await self._get(path, params=p)
            if not data:
                break
            results.extend(data)
            if len(data) < 100:
                break
            p["page"] += 1
            await asyncio.sleep(0.08)  # be polite to GitHub API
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
        params: dict = {"sha": branch, "per_page": 100}
        if since:
            params["since"] = since.isoformat()
        return await self._get_paginated(f"/repos/{full_name}/commits", params)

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

    async def get_contributors(self, full_name: str) -> list[dict]:
        return await self._get_paginated(f"/repos/{full_name}/contributors")

    async def get_releases(self, full_name: str) -> list[dict]:
        return await self._get_paginated(f"/repos/{full_name}/releases")
