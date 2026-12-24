import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.graph.service import GRAPH_WRITE_BATCH_SIZE, GraphConstructionService


@pytest.mark.asyncio
async def test_large_commit_graph_uses_bounded_batched_writes(monkeypatch):
    project_id = uuid.uuid4()
    project = SimpleNamespace(
        id=project_id,
        name="Large project",
        github_repo_full_name="owner/repo",
        created_at=datetime.now(timezone.utc),
    )
    commits = [
        SimpleNamespace(
            sha=f"{index:040x}",
            message=f"commit {index} fixes #7",
            committed_at=datetime.now(timezone.utc),
            additions=1,
            deletions=0,
            project_id=project_id,
            author_email=f"developer{index}@example.com",
            author_name=f"Developer {index}",
            changed_files=None,
        )
        for index in range(GRAPH_WRITE_BATCH_SIZE + 1)
    ]
    issue = SimpleNamespace(
        issue_key="#7",
        source="github",
        external_id="7",
        summary="Bug report",
        status="open",
        priority=None,
        url="https://github.com/owner/repo/issues/7",
        is_closed=False,
    )

    def result_for(rows):
        return SimpleNamespace(
            scalar_one_or_none=lambda: rows[0] if rows else None,
            scalars=lambda: SimpleNamespace(all=lambda: rows),
        )

    db = SimpleNamespace(
        execute=AsyncMock(
            side_effect=[
                result_for([project]),
                result_for([issue]),
                result_for(commits),
                result_for([]),
            ]
        )
    )
    run_query = AsyncMock(return_value=[])
    monkeypatch.setattr("app.graph.service.run_query", run_query)
    progress_updates = []

    async def report_progress(progress, stage, message):
        progress_updates.append((progress, stage, message))

    stats = await GraphConstructionService(db).build_project_graph(
        str(project_id),
        progress_callback=report_progress,
    )

    assert stats["commits"] == GRAPH_WRITE_BATCH_SIZE + 1
    assert stats["developers"] == GRAPH_WRITE_BATCH_SIZE + 1
    assert stats["issues"] == 1
    assert stats["relationships"] == 3 * (GRAPH_WRITE_BATCH_SIZE + 1) + 2
    assert progress_updates[-1][0] == 98
    assert all(
        earlier[0] <= later[0]
        for earlier, later in zip(progress_updates, progress_updates[1:])
    )

    batched_calls = [
        call for call in run_query.await_args_list
        if "UNWIND $rows AS row" in call.args[0]
    ]
    assert batched_calls
    assert all(
        0 < len(call.args[1]["rows"]) <= GRAPH_WRITE_BATCH_SIZE
        for call in batched_calls
    )
    assert any(
        "REFERENCES" in call.args[0] and call.args[1]["rows"][0]["issue_id"].endswith(":github:7")
        for call in batched_calls
    )
