import httpx
import pytest

from app.ingestion.github_client import GitHubClient


@pytest.mark.asyncio
async def test_github_issue_fetch_excludes_pull_requests():
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/repos/owner/repo/issues"
        return httpx.Response(
            200,
            json=[
                {"number": 4, "title": "Issue"},
                {"number": 5, "title": "Pull request", "pull_request": {"url": "example"}},
            ],
        )

    client = GitHubClient("test-token")
    await client.close()
    client._http = httpx.AsyncClient(
        base_url="https://api.github.com",
        transport=httpx.MockTransport(handler),
    )
    try:
        issues = await client.get_issues("owner/repo")
    finally:
        await client.close()

    assert [issue["number"] for issue in issues] == [4]
