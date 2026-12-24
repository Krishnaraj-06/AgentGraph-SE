import assert from "node:assert/strict";
import test from "node:test";

import {
  allocateDirectNeighbors,
  edgeMatchesDateWindow,
  filterTimelineItemsBySelection,
  getIdentityInvalidationKeys,
  matchesDateWindow,
} from "../src/lib/insight-filters.ts";
import type { ExplorerEdge, ExplorerNode, TimelineItem } from "../src/lib/graph-api.ts";

test("issue #2: allocateDirectNeighbors keeps PRs, Issues, and all 9 Themes visible when non-commits > 8", () => {
  const neighbors: { node: ExplorerNode }[] = [
    ...Array.from({ length: 9 }, (_, i) => ({
      node: {
        id: `theme:t-${i}`,
        type: "theme" as const,
        label: `Theme ${i + 1}`,
        subtitle: "2025-10-01 to 2026-12-16",
        url: null,
        date: "2026-12-16",
        meta: {},
      },
    })),
    {
      node: {
        id: "issue:#4",
        type: "issue" as const,
        label: "#4: security check",
        subtitle: "open",
        url: null,
        date: "2026-12-17",
        meta: {},
      },
    },
    ...Array.from({ length: 3 }, (_, i) => ({
      node: {
        id: `pr:${i + 1}`,
        type: "pr" as const,
        label: `PR #${i + 1}`,
        subtitle: "merged",
        url: null,
        date: "2026-12-16",
        meta: {},
      },
    })),
  ];

  const { visible, hiddenCount } = allocateDirectNeighbors(neighbors, 0);
  assert.equal(hiddenCount, 0);
  assert.equal(visible.length, 13);
  assert.equal(
    visible.filter((v) => v.node.type === "pr").length,
    3,
    "All 3 PRs remain visible on initial render"
  );
  assert.equal(
    visible.filter((v) => v.node.type === "issue").length,
    1,
    "Open issue remains visible on initial render"
  );
});

test("issue #3: matchesDateWindow keeps contributors/themes overlapping the selected range", () => {
  assert.equal(matchesDateWindow("2025-09-05", "2026-12-16", "", "2025-12-01"), true);
  assert.equal(matchesDateWindow("2026-12-10", "2026-12-16", "", "2025-12-01"), false);

  const krNode: ExplorerNode = {
    id: "person:login:krishnaraj-06",
    type: "person",
    label: "Krishnaraj Singh",
    subtitle: "@krishnaraj-06",
    url: null,
    date: "2026-12-16",
    date_start: "2025-09-05",
    date_end: "2026-12-16",
    meta: {},
  };
  const faceTheme: ExplorerNode = {
    id: "theme:face-verification",
    type: "theme",
    label: "Face verification",
    subtitle: "2025-10-01 to 2025-11-01",
    url: null,
    date: "2025-11-01",
    date_start: "2025-10-01",
    date_end: "2025-11-01",
    meta: {},
  };
  const edge: ExplorerEdge = {
    id: "e1",
    source: krNode.id,
    target: faceTheme.id,
    type: "worked_on",
    label: "worked on",
    date: "2025-11-01",
    date_start: "2025-10-01",
    date_end: "2025-11-01",
  };
  assert.equal(edgeMatchesDateWindow(edge, krNode, faceTheme, "", "2025-12-01"), true);
  assert.equal(edgeMatchesDateWindow(edge, krNode, faceTheme, "2026-01-01", ""), false);
});

test("issue #4: getIdentityInvalidationKeys covers Overview, Timeline, People, Next Steps, and Graph Explorer", () => {
  const keys = getIdentityInvalidationKeys("apsit-engineer", "proj-1");
  const roots = keys.map((k) => k[0]);
  assert.deepEqual(roots, [
    "graph-overview",
    "graph-timeline",
    "graph-people",
    "graph-next-steps",
    "graph-explorer",
  ]);
});

test("issue #7: filterTimelineItemsBySelection scopes related PRs and issues to matching contributor commits", () => {
  const items: TimelineItem[] = [
    {
      kind: "period",
      id: "2025-11",
      label: "November 2025",
      granularity: "month",
      start_date: "2025-11-01",
      end_date: "2025-11-30",
      commit_count: 2,
      themes: [
        {
          theme_id: "faculty-dashboard-exports",
          label: "Faculty dashboard & exports",
          summary: "Built CSV export and fixed filters across 2 PRs.",
          status_note: "Merged in PR #2",
          date_start: "2025-11-10",
          date_end: "2025-11-20",
          commit_count: 2,
          people: [
            { id: "p1", name: "Alice", github_login: "alice" },
            { id: "p2", name: "Bob", github_login: "bob" },
          ],
          related_prs: [
            { number: 2, title: "CSV export", state: "merged", url: null },
          ],
          related_issues: [
            { issue_key: "#9", summary: "Export bug", status: "closed", is_closed: true, url: null },
          ],
          commits: [
            {
              sha: "111",
              short_sha: "111",
              message: "Add CSV button",
              first_line: "Add CSV button",
              committed_at: "2025-11-10T10:00:00Z",
              author_id: "p1",
              author_name: "Alice",
              author_login: "alice",
              changed_files: ["export.tsx"],
              changed_files_total: 1,
              files_fetched: true,
              github_url: null,
              evidence_reasons: [],
              linked_pr_numbers: [2],
              linked_issue_keys: ["#9"],
            },
            {
              sha: "222",
              short_sha: "222",
              message: "Tweak table padding",
              first_line: "Tweak table padding",
              committed_at: "2025-11-20T10:00:00Z",
              author_id: "p2",
              author_name: "Bob",
              author_login: "bob",
              changed_files: ["table.css"],
              changed_files_total: 1,
              files_fetched: true,
              github_url: null,
              evidence_reasons: [],
              linked_pr_numbers: [],
              linked_issue_keys: [],
            },
          ],
        },
      ],
    },
  ];

  const bobFiltered = filterTimelineItemsBySelection(items, "all", "p2");
  assert.equal(bobFiltered.length, 1);
  const period = bobFiltered[0];
  assert.equal(period.kind, "period");
  if (period.kind === "period") {
    const card = period.themes[0];
    assert.equal(card.commit_count, 1);
    assert.equal(card.related_prs.length, 0);
    assert.equal(card.related_issues.length, 0);
    assert.equal(card.summary, "Tweak table padding");
  }
});
