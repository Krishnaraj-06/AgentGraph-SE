"""
Repository Agent — Analyzes GitHub commits, pull requests, files, and contributors.
"""

from datetime import datetime, timedelta, timezone
from typing import Any
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.graph.insights import (
    _ensure_utc,
    extract_github_noreply_login,
    resolve_contributor_identities,
)
from app.graph.timeline import parse_changed_files, split_clean_and_noise_files
from app.models.engineering import (
    Commit,
    ContributorIdentityMatch,
    Project,
    PullRequest,
)
from app.schemas.copilot import CopilotEvidence

logger = get_logger(__name__)


def _dedup_commits(commits: list[Commit]) -> list[Commit]:
    dedup: dict[str, Commit] = {}
    for c in commits:
        existing = dedup.get(c.sha)
        if existing is None:
            dedup[c.sha] = c
            continue
        existing_score = (1 if existing.changed_files else 0) + (
            1 if getattr(existing, "author_login", None) else 0
        )
        new_score = (1 if c.changed_files else 0) + (
            1 if getattr(c, "author_login", None) else 0
        )
        if new_score > existing_score:
            dedup[c.sha] = c
    return sorted(dedup.values(), key=lambda c: _ensure_utc(c.committed_at), reverse=True)


class RepositoryAgent:
    """Specialized agent for repository telemetry and Git activity reasoning."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_repository_summary(self, project_id: str) -> dict[str, Any]:
        """Fetch deduplicated repository stats, merged contributors, hotspots, and PR activity."""
        p_res = await self.db.execute(select(Project).where(Project.id == project_id))
        project = p_res.scalar_one_or_none()
        if not project:
            return {}

        commits_res = await self.db.execute(
            select(Commit)
            .where(Commit.project_id == project_id)
            .order_by(Commit.committed_at.desc())
        )
        unique_commits = _dedup_commits(list(commits_res.scalars().all()))

        prs_res = await self.db.execute(
            select(PullRequest)
            .where(PullRequest.project_id == project_id)
            .order_by(PullRequest.updated_at.desc())
        )
        prs = list(prs_res.scalars().all())

        matches_res = await self.db.execute(
            select(ContributorIdentityMatch).where(
                ContributorIdentityMatch.project_id == project_id
            )
        )
        identity_matches = list(matches_res.scalars().all())

        now_utc = datetime.now(timezone.utc)
        since_7d = now_utc - timedelta(days=7)
        since_30d = now_utc - timedelta(days=30)

        commits_7d = sum(1 for c in unique_commits if _ensure_utc(c.committed_at) >= since_7d)
        commits_30d = sum(1 for c in unique_commits if _ensure_utc(c.committed_at) >= since_30d)

        identities = resolve_contributor_identities(
            unique_commits, prs, matches=identity_matches, now=now_utc
        )
        resolved_by_id = {c["id"]: c for c in identities["all_contributors"]}
        alias_lookup: dict[str, str] = {}
        email_by_id: dict[str, str] = {}
        for c in identities["all_contributors"]:
            if c.get("github_login"):
                alias_lookup[c["github_login"].lower()] = c["id"]
            alias_lookup[c["name"].strip().lower()] = c["id"]
            for al in c.get("aliases", []):
                alias_lookup[al.strip().lower()] = c["id"]

        # Map each deduplicated commit to its merged contributor + accumulate clean file hotspots
        commit_counts_by_person: dict[str, int] = {}
        file_counts: dict[str, int] = {}
        branch_counts: dict[str, int] = {}
        resolved_author_for_sha: dict[str, str] = {}

        for c in unique_commits:
            email = (getattr(c, "author_email", None) or "").strip().lower()
            explicit_login = (getattr(c, "author_login", None) or "").strip().lower() or None
            login = explicit_login or extract_github_noreply_login(email)
            raw_name = (getattr(c, "author_name", None) or "Unknown").strip()

            person_id = None
            for cand in [
                f"login:{login}" if login else None,
                f"email:{email}" if email else None,
                f"name:{raw_name.lower()}",
            ]:
                if cand and cand in resolved_by_id:
                    person_id = cand
                    break
            if not person_id:
                person_id = (
                    (alias_lookup.get(login) if login else None)
                    or alias_lookup.get(raw_name.lower())
                    or f"name:{raw_name.lower()}"
                )

            if person_id in resolved_by_id:
                commit_counts_by_person[person_id] = commit_counts_by_person.get(person_id, 0) + 1
                if email and person_id not in email_by_id:
                    email_by_id[person_id] = email
                resolved_author_for_sha[c.sha] = resolved_by_id[person_id]["name"]
            else:
                resolved_author_for_sha[c.sha] = raw_name

            if c.branch:
                branch_counts[c.branch] = branch_counts.get(c.branch, 0) + 1

            raw_files, _ = parse_changed_files(getattr(c, "changed_files", None))
            clean_files, _ = split_clean_and_noise_files(raw_files)
            for path in clean_files:
                file_counts[path] = file_counts.get(path, 0) + 1

        contributors = [
            {
                "id": p["id"],
                "name": p["name"],
                "email": email_by_id.get(p["id"]) or (
                    f"@{p['github_login']}" if p.get("github_login") else ""
                ),
                "github_login": p.get("github_login"),
                "aliases": p.get("aliases", []),
                "merged": p.get("merged", False),
                "active_last_30d": p.get("active_last_30d", False),
                "last_active_at": p.get("last_active_at"),
                "commits": commit_counts_by_person.get(p["id"], 0),
            }
            for p in identities["all_contributors"]
        ]
        contributors.sort(
            key=lambda x: (-x["commits"], x["name"].casefold())
        )

        top_files = sorted(file_counts.items(), key=lambda x: (-x[1], x[0].casefold()))[:15]
        active_branches = [
            {"name": b, "commits": cnt}
            for b, cnt in sorted(branch_counts.items(), key=lambda x: (-x[1], x[0]))[:10]
        ]

        open_prs_count = sum(1 for pr in prs if pr.state == "open")
        merged_prs_count = sum(1 for pr in prs if pr.state == "merged")
        closed_prs_count = sum(1 for pr in prs if pr.state == "closed")

        return {
            "project_name": project.name,
            "github_repo": project.github_repo_full_name,
            "default_branch": project.default_branch,
            "synced_at": project.synced_at.isoformat() if project.synced_at else None,
            "total_commits": len(unique_commits),
            "commits_last_7d": commits_7d,
            "commits_last_30d": commits_30d,
            "active_contributors_30d": len(identities["active_contributors_30d"]),
            "all_time_contributors": identities["all_time_count"],
            "contributors": contributors,
            "recent_commits": [
                {
                    "sha": c.sha[:7],
                    "full_sha": c.sha,
                    "message": c.message.strip(),
                    "author": resolved_author_for_sha.get(c.sha, c.author_name),
                    "email": c.author_email,
                    "branch": c.branch,
                    "committed_at": c.committed_at.isoformat() if c.committed_at else None,
                    "additions": c.additions,
                    "deletions": c.deletions,
                }
                for c in unique_commits[:15]
            ],
            "total_prs": len(prs),
            "open_prs": open_prs_count,
            "merged_prs": merged_prs_count,
            "closed_prs": closed_prs_count,
            "recent_prs": [
                {
                    "number": pr.number,
                    "title": pr.title,
                    "body": (pr.body or "").strip()[:300] if pr.body else None,
                    "state": pr.state,
                    "author": (
                        resolved_by_id[alias_lookup[pr.author.strip().lower()]]["name"]
                        if pr.author and pr.author.strip().lower() in alias_lookup
                        else pr.author
                    ),
                    "base_branch": pr.base_branch,
                    "head_branch": pr.head_branch,
                    "created_at": pr.created_at.isoformat() if pr.created_at else None,
                    "merged_at": pr.merged_at.isoformat() if pr.merged_at else None,
                    "review_count": pr.review_count,
                }
                for pr in prs[:15]
            ],
            "active_branches": active_branches,
            "top_modified_files": [{"path": f[0], "count": f[1]} for f in top_files],
        }

    def extract_evidence(self, summary: dict[str, Any]) -> list[CopilotEvidence]:
        """Extract structured evidence objects from repository summary."""
        evidence: list[CopilotEvidence] = []
        for c in summary.get("recent_commits", [])[:4]:
            evidence.append(
                CopilotEvidence(
                    type="commit",
                    id=c["full_sha"],
                    title=f"Commit {c['sha']}: {c['message'].splitlines()[0][:60]}",
                    detail=f"Author: {c['author']}, Changes: +{c['additions']}/-{c['deletions']}",
                )
            )
        for pr in summary.get("recent_prs", [])[:4]:
            evidence.append(
                CopilotEvidence(
                    type="pull_request",
                    id=str(pr["number"]),
                    title=f"PR #{pr['number']}: {pr['title']}",
                    detail=f"Status: {pr['state'].upper()}, Author: {pr['author']}, Target: {pr['base_branch']}",
                )
            )
        for f in summary.get("top_modified_files", [])[:3]:
            evidence.append(
                CopilotEvidence(
                    type="file",
                    id=f["path"],
                    title=f"Hotspot File: {f['path']}",
                    detail=f"Modified {f['count']} times across synced commits",
                )
            )
        for d in summary.get("contributors", [])[:3]:
            ident = d.get("email") or d.get("github_login") or d.get("id") or d["name"]
            detail = (
                f"{d['commits']} commits authored"
                if d.get("commits")
                else "Synced PR/repository contributor"
            )
            evidence.append(
                CopilotEvidence(
                    type="developer",
                    id=str(ident),
                    title=f"Contributor: {d['name']}",
                    detail=detail,
                )
            )
        return evidence
