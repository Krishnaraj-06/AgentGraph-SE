import asyncio
import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.ingestion.github_client import GitHubClient, GitHubRateLimitError
from app.models.engineering import Commit, Issue, Project, PullRequest

logger = get_logger(__name__)

RATE_LIMIT_RESERVE_DEFAULT = 25


def _parse_dt(val: str | None) -> datetime | None:
    if not val:
        return None
    return datetime.fromisoformat(val.replace("Z", "+00:00"))


class GitHubIngestionService:
    def __init__(self, db: AsyncSession):
        self._db = db

    async def _get_commit_details(
        self,
        client: GitHubClient,
        repo_full_name: str,
        commits: list[dict],
        *,
        reserve_quota: int = RATE_LIMIT_RESERVE_DEFAULT,
        batch_size: int = 30,
    ) -> list[dict]:
        semaphore = asyncio.Semaphore(10)
        rate_limited = False

        async def fetch(sha: str) -> dict:
            nonlocal rate_limited
            if rate_limited:
                return {}
            async with semaphore:
                if rate_limited:
                    return {}
                remaining = getattr(client, "rate_limit_remaining", None)
                if isinstance(remaining, int) and remaining <= reserve_quota:
                    rate_limited = True
                    return {}
                try:
                    return await client.get_commit_detail(repo_full_name, sha)
                except GitHubRateLimitError:
                    rate_limited = True
                    logger.warning(
                        "Hit GitHub rate limit while fetching commit %s in %s; stopping detail batch cleanly.",
                        sha,
                        repo_full_name,
                    )
                    return {}
                except Exception:
                    logger.warning(
                        "Could not fetch details for commit %s in %s",
                        sha,
                        repo_full_name,
                        exc_info=True,
                    )
                    return {}

        all_details: list[dict] = []
        for idx in range(0, len(commits), batch_size):
            batch = commits[idx : idx + batch_size]
            if rate_limited:
                all_details.extend({} for _ in batch)
                continue
            remaining = getattr(client, "rate_limit_remaining", None)
            if isinstance(remaining, int) and remaining <= reserve_quota:
                rate_limited = True
                logger.info(
                    "Pausing commit-detail fetch for %s at GitHub rate limit reserve (%s remaining <= %s).",
                    repo_full_name,
                    remaining,
                    reserve_quota,
                )
                all_details.extend({} for _ in batch)
                continue

            batch_results = await asyncio.gather(*(fetch(commit["sha"]) for commit in batch))
            all_details.extend(batch_results)

            if idx + batch_size < len(commits) and not rate_limited:
                rem_after = getattr(client, "rate_limit_remaining", None)
                if isinstance(rem_after, int) and rem_after < reserve_quota + 40:
                    await asyncio.sleep(0.1)

        return all_details

    async def backfill_missing_commit_files(
        self,
        project: Project,
        token: str | None = None,
        *,
        reserve_quota: int = RATE_LIMIT_RESERVE_DEFAULT,
        batch_size: int = 25,
        max_commits: int | None = None,
        max_prs: int | None = None,
    ) -> dict:
        """
        Fetch changed_files for commits where changed_files IS NULL and commit_shas
        for PRs where commit_shas IS NULL, respecting GitHub rate limits.
        """
        repo_full_name = project.github_repo_full_name
        if not repo_full_name:
            raise ValueError("Project has no GitHub repo linked")

        missing_res = await self._db.execute(
            select(Commit)
            .where(Commit.project_id == project.id, Commit.changed_files.is_(None))
            .order_by(Commit.committed_at.desc())
        )
        missing_rows = missing_res.scalars().all()

        # Deduplicate by SHA so duplicate rows share one GitHub API request
        unique_shas: list[str] = []
        seen_shas: set[str] = set()
        for row in missing_rows:
            if row.sha not in seen_shas:
                seen_shas.add(row.sha)
                unique_shas.append(row.sha)

        prs_res = await self._db.execute(
            select(PullRequest).where(
                PullRequest.project_id == project.id,
                PullRequest.commit_shas.is_(None),
            )
        )
        missing_prs = prs_res.scalars().all()

        if not unique_shas and not missing_prs:
            return {
                "commits_updated": 0,
                "prs_updated": 0,
                "remaining_missing_commits": 0,
                "rate_limit_remaining": None,
                "rate_limit_reset": None,
                "stopped_for_rate_limit": False,
            }

        client = GitHubClient(token)
        if not getattr(client, "authenticated", bool((token or "").strip())):
            reserve_quota = min(reserve_quota, 5)
            unique_shas = unique_shas[:25]
        if max_commits is not None and max_commits >= 0:
            unique_shas = unique_shas[:max_commits]
        if max_prs is not None and max_prs >= 0:
            missing_prs = missing_prs[:max_prs]
        commits_updated = 0
        prs_updated = 0
        stopped_for_rate_limit = False

        try:
            if unique_shas:
                details = await self._get_commit_details(
                    client,
                    repo_full_name,
                    [{"sha": sha} for sha in unique_shas],
                    reserve_quota=reserve_quota,
                    batch_size=batch_size,
                )
                for sha, detail in zip(unique_shas, details):
                    if not detail:
                        stopped_for_rate_limit = True
                        continue
                    changed_files = [
                        f["filename"] for f in detail.get("files", []) if f.get("filename")
                    ]
                    stats = detail.get("stats", {}) or {}
                    gh_login = (detail.get("author") or {}).get("login")
                    values: dict = {
                        "changed_files": json.dumps(changed_files),
                        "additions": stats.get("additions", 0),
                        "deletions": stats.get("deletions", 0),
                    }
                    await self._db.execute(
                        update(Commit)
                        .where(Commit.project_id == project.id, Commit.sha == sha)
                        .values(**values)
                    )
                    if gh_login:
                        await self._db.execute(
                            update(Commit)
                            .where(
                                Commit.project_id == project.id,
                                Commit.sha == sha,
                                Commit.author_login.is_(None),
                            )
                            .values(author_login=gh_login)
                        )
                    commits_updated += 1

            for pr in missing_prs:
                remaining = getattr(client, "rate_limit_remaining", None)
                if isinstance(remaining, int) and remaining <= reserve_quota:
                    stopped_for_rate_limit = True
                    break
                try:
                    raw_pr_commits = await client.get_pr_commits(repo_full_name, pr.number)
                    shas = [c["sha"] for c in raw_pr_commits if c.get("sha")]
                    pr.commit_shas = json.dumps(shas)
                    prs_updated += 1
                except GitHubRateLimitError:
                    stopped_for_rate_limit = True
                    break
                except Exception:
                    logger.warning("Could not fetch PR #%s commits in %s", pr.number, repo_full_name)

            await self._db.flush()
            remaining_missing = len(unique_shas) - commits_updated
            return {
                "commits_updated": commits_updated,
                "prs_updated": prs_updated,
                "remaining_missing_commits": max(0, remaining_missing),
                "rate_limit_remaining": getattr(client, "rate_limit_remaining", None),
                "rate_limit_reset": getattr(client, "rate_limit_reset", None),
                "stopped_for_rate_limit": stopped_for_rate_limit,
            }
        finally:
            await client.close()

    async def ingest(
        self,
        project: Project,
        token: str | None = None,
        *,
        progress_callback: Callable[[int, str, str], Awaitable[None]] | None = None,
    ) -> dict:
        """
        Fast concurrent ingestion for a project's linked GitHub repo.
        Supports workspace PATs (with GraphQL PR+review batching) and public fallback.
        """
        repo_full_name = project.github_repo_full_name
        if not repo_full_name:
            raise ValueError("Project has no GitHub repo linked")

        client = GitHubClient(token)
        is_authenticated = bool(getattr(client, "authenticated", bool((token or "").strip())))
        effective_reserve = RATE_LIMIT_RESERVE_DEFAULT if is_authenticated else 5
        summary = {"commits": 0, "pull_requests": 0, "issues": 0, "skipped_commits": 0}

        try:
            if progress_callback:
                await progress_callback(8, "fetching", f"Fetching {repo_full_name} metadata, commits, PRs & issues in parallel")

            default_branch = project.default_branch
            since = project.synced_at  # incremental sync

            async def _fetch_repo_meta() -> dict:
                if hasattr(client, "get_repo"):
                    try:
                        return await client.get_repo(repo_full_name) or {}
                    except Exception:
                        logger.warning("Could not fetch repo metadata for %s", repo_full_name)
                return {}

            async def _fetch_langs() -> dict:
                if hasattr(client, "get_repo_languages"):
                    try:
                        return await client.get_repo_languages(repo_full_name) or {}
                    except Exception:
                        pass
                return {}

            async def _fetch_readme() -> str | None:
                if hasattr(client, "get_repo_readme"):
                    try:
                        return await client.get_repo_readme(repo_full_name)
                    except Exception:
                        pass
                return None

            async def _fetch_prs() -> list[dict]:
                if hasattr(client, "get_pull_requests_graphql") and is_authenticated:
                    gql_prs = await client.get_pull_requests_graphql(repo_full_name)
                    if gql_prs is not None:
                        return gql_prs
                return await client.get_pull_requests(repo_full_name, state="all")

            repo_meta, langs, readme_text, raw_commits, raw_prs, raw_issues = await asyncio.gather(
                _fetch_repo_meta(),
                _fetch_langs(),
                _fetch_readme(),
                client.get_commits(repo_full_name, branch=default_branch or "HEAD", since=since),
                _fetch_prs(),
                client.get_issues(repo_full_name, state="all"),
            )

            if repo_meta.get("default_branch"):
                default_branch = repo_meta["default_branch"]

            # Enrich Project.description with real GitHub description, languages, topics, and README excerpt
            desc_parts: list[str] = []
            if repo_meta.get("description"):
                desc_parts.append(str(repo_meta["description"]).strip())
            if repo_meta.get("topics") and isinstance(repo_meta["topics"], list):
                desc_parts.append("Topics: " + ", ".join(str(t) for t in repo_meta["topics"][:10]))
            if langs:
                top_langs = sorted(langs.items(), key=lambda x: -x[1])[:6]
                desc_parts.append("Languages: " + ", ".join(k for k, _ in top_langs))
            if readme_text:
                import re as _re

                clean_readme = _re.sub(r"<!--.*?(?:-->|$)", " ", readme_text, flags=_re.DOTALL)
                clean_readme = _re.sub(r"<[^>]+>", " ", clean_readme)
                clean_readme = _re.sub(r"!\[[^\]]*\]\([^)]+\)", " ", clean_readme)
                clean_readme = _re.sub(r"\s+", " ", clean_readme).strip()
                if clean_readme:
                    desc_parts.append("README: " + clean_readme[:1800])
            enriched_description = " | ".join(p for p in desc_parts if p)[:4000] if desc_parts else None

            if progress_callback:
                await progress_callback(
                    45,
                    "commits",
                    f"Processing {len(raw_commits)} commits, {len(raw_prs)} PRs & {len(raw_issues)} issues",
                )

            # ── Commits ────────────────────────────────────────────────────
            logger.info("Ingesting commits for %s", repo_full_name)

            existing_shas = set()
            if raw_commits:
                result = await self._db.execute(
                    select(Commit.sha).where(Commit.project_id == project.id)
                )
                existing_shas = {r[0] for r in result.fetchall()}

            new_commits = []
            login_updates: dict[str, str] = {}
            for rc in raw_commits:
                sha = rc["sha"]
                gh_login = (rc.get("author") or {}).get("login")
                if sha in existing_shas:
                    summary["skipped_commits"] += 1
                    if gh_login:
                        login_updates[sha] = gh_login
                    continue
                existing_shas.add(sha)
                new_commits.append(rc)

            if login_updates:
                for sha, gh_login in login_updates.items():
                    await self._db.execute(
                        update(Commit)
                        .where(
                            Commit.project_id == project.id,
                            Commit.sha == sha,
                            Commit.author_login.is_(None),
                        )
                        .values(author_login=gh_login)
                    )

            # Fetch details in rate-limit-aware parallel batches (GraphQL or fast REST handles PRs separately).
            detail_cap = 60 if is_authenticated else 15
            detail_targets = new_commits[:detail_cap]
            details = await self._get_commit_details(
                client,
                repo_full_name,
                detail_targets,
                reserve_quota=effective_reserve,
            )
            details_by_sha = {
                commit["sha"]: detail
                for commit, detail in zip(detail_targets, details)
            }

            for rc in new_commits:
                sha = rc["sha"]
                detail = details_by_sha.get(sha) or {}
                additions = detail.get("stats", {}).get("additions", 0)
                deletions = detail.get("stats", {}).get("deletions", 0)
                changed_files = [
                    file["filename"]
                    for file in detail.get("files", [])
                    if file.get("filename")
                ]
                has_detail = bool(detail)
                commit_data = rc.get("commit", {})
                author = commit_data.get("author", {})
                github_author = rc.get("author") or {}
                parents = rc.get("parents")
                commit = Commit(
                    project_id=project.id,
                    sha=sha,
                    message=commit_data.get("message", "")[:5000],
                    author_name=author.get("name", "Unknown"),
                    author_email=author.get("email", ""),
                    author_login=github_author.get("login"),
                    branch=default_branch,
                    on_default_branch=True,
                    parent_count=len(parents) if isinstance(parents, list) else None,
                    committed_at=_parse_dt(author.get("date")) or datetime.now(UTC),
                    additions=additions,
                    deletions=deletions,
                    changed_files=json.dumps(changed_files) if has_detail else None,
                )
                self._db.add(commit)
                summary["commits"] += 1

            if progress_callback:
                await progress_callback(70, "pull_requests", f"Saving {len(raw_prs)} pull requests & review links")

            # ── Pull Requests ───────────────────────────────────────────────
            logger.info("Ingesting PRs for %s", repo_full_name)

            existing_pr_numbers: set[int] = set()
            if raw_prs:
                result = await self._db.execute(
                    select(PullRequest.number).where(PullRequest.project_id == project.id)
                )
                existing_pr_numbers = {r[0] for r in result.fetchall()}

            pr_detail_limit = 40 if is_authenticated else 10
            new_pr_idx = 0
            for rp in raw_prs:
                number = rp["number"]
                state = rp.get("state", "open")
                if rp.get("merged_at"):
                    state = "merged"

                gql_reviews = rp.get("_graphql_reviews_count")
                gql_shas = rp.get("_graphql_commit_shas")

                if number in existing_pr_numbers:
                    # Update state, merge SHA, and review count for existing PRs
                    update_vals: dict = {
                        "state": state,
                        "merged_at": _parse_dt(rp.get("merged_at")),
                        "updated_at": _parse_dt(rp.get("updated_at")) or datetime.now(UTC),
                    }
                    if rp.get("merge_commit_sha"):
                        update_vals["merge_commit_sha"] = rp.get("merge_commit_sha")
                    if gql_reviews is not None:
                        update_vals["review_count"] = int(gql_reviews)
                    elif new_pr_idx < pr_detail_limit and hasattr(client, "get_pr_reviews"):
                        remaining_now = getattr(client, "rate_limit_remaining", None)
                        if remaining_now is None or remaining_now > effective_reserve + 5:
                            try:
                                refreshed_reviews = await client.get_pr_reviews(repo_full_name, number)
                                update_vals["review_count"] = len(refreshed_reviews)
                            except Exception:
                                pass
                    if gql_shas is not None:
                        update_vals["commit_shas"] = json.dumps(gql_shas)
                    new_pr_idx += 1
                    await self._db.execute(
                        update(PullRequest)
                        .where(PullRequest.project_id == project.id, PullRequest.number == number)
                        .values(**update_vals)
                    )
                    continue

                if gql_reviews is not None:
                    review_count = int(gql_reviews)
                else:
                    reviews = []
                    remaining_now = getattr(client, "rate_limit_remaining", None)
                    fetch_pr_extra = (
                        new_pr_idx < pr_detail_limit
                        and (is_authenticated or (remaining_now is None or remaining_now > effective_reserve + 8))
                    )
                    if fetch_pr_extra:
                        try:
                            reviews = await client.get_pr_reviews(repo_full_name, number)
                        except Exception:
                            pass
                    review_count = len(reviews)

                if gql_shas is not None:
                    pr_commit_shas: list[str] | None = list(gql_shas)
                else:
                    pr_commit_shas = None
                    remaining_now = getattr(client, "rate_limit_remaining", None)
                    fetch_pr_extra = (
                        new_pr_idx < pr_detail_limit
                        and (is_authenticated or (remaining_now is None or remaining_now > effective_reserve + 8))
                    )
                    if fetch_pr_extra and hasattr(client, "get_pr_commits"):
                        try:
                            raw_pr_commits = await client.get_pr_commits(repo_full_name, number)
                            pr_commit_shas = [c["sha"] for c in raw_pr_commits if c.get("sha")]
                        except Exception:
                            pr_commit_shas = None
                new_pr_idx += 1

                pr = PullRequest(
                    project_id=project.id,
                    number=number,
                    title=rp.get("title", "")[:500],
                    body=(rp.get("body") or "")[:5000],
                    state=state,
                    author=rp.get("user", {}).get("login", "unknown"),
                    base_branch=rp.get("base", {}).get("ref", ""),
                    head_branch=rp.get("head", {}).get("ref", ""),
                    created_at=_parse_dt(rp.get("created_at")) or datetime.now(UTC),
                    updated_at=_parse_dt(rp.get("updated_at")) or datetime.now(UTC),
                    merged_at=_parse_dt(rp.get("merged_at")),
                    review_count=review_count,
                    commit_shas=json.dumps(pr_commit_shas) if pr_commit_shas is not None else None,
                    merge_commit_sha=rp.get("merge_commit_sha"),
                )
                self._db.add(pr)
                summary["pull_requests"] += 1

            if progress_callback:
                await progress_callback(86, "issues", f"Saving {len(raw_issues)} issues & finishing up")

            # ── GitHub Issues ──────────────────────────────────────────────
            logger.info("Ingesting issues for %s", repo_full_name)
            if raw_issues:
                result = await self._db.execute(
                    select(Issue).where(
                        Issue.project_id == project.id,
                        Issue.source == "github",
                    )
                )
                existing_issues = {
                    issue.external_id: issue for issue in result.scalars().all()
                }
                for raw_issue in raw_issues:
                    external_id = str(raw_issue["number"])
                    issue = existing_issues.get(external_id)
                    state = raw_issue.get("state", "open")
                    values = {
                        "issue_key": f"#{external_id}",
                        "summary": (raw_issue.get("title") or "")[:500],
                        "description": (raw_issue.get("body") or "")[:10000] or None,
                        "status": state,
                        "priority": None,
                        "issue_type": "issue",
                        "url": raw_issue.get("html_url"),
                        "assignee": (raw_issue.get("assignee") or {}).get("login"),
                        "reporter": (raw_issue.get("user") or {}).get("login"),
                        "created_at": _parse_dt(raw_issue.get("created_at")),
                        "updated_at": _parse_dt(raw_issue.get("updated_at")),
                        "is_closed": state == "closed",
                    }
                    if issue:
                        for key, value in values.items():
                            setattr(issue, key, value)
                    else:
                        self._db.add(
                            Issue(
                                project_id=project.id,
                                source="github",
                                external_id=external_id,
                                **values,
                            )
                        )
                    summary["issues"] += 1

            # ── Mark sync time ──────────────────────────────────────────────
            project_values: dict = {"synced_at": datetime.now(UTC)}
            if default_branch:
                project_values["default_branch"] = default_branch
            if enriched_description:
                project_values["description"] = enriched_description
            await self._db.execute(
                update(Project)
                .where(Project.id == project.id)
                .values(**project_values)
            )
            await self._db.flush()
            logger.info("Ingestion complete for %s: %s", repo_full_name, summary)

        finally:
            await client.close()

        return summary
