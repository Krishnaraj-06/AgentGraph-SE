import type {
  ExplorerEdge,
  ExplorerNode,
  ExplorerNodeType,
  TimelineItem,
  TimelinePeriodItem,
} from "./graph-api";

export const IDENTITY_INSIGHT_QUERY_ROOTS = [
  "graph-overview",
  "graph-timeline",
  "graph-people",
  "graph-next-steps",
  "graph-explorer",
] as const;

export function getIdentityInvalidationKeys(workspace: string, projectId: string) {
  return IDENTITY_INSIGHT_QUERY_ROOTS.map((root) => [root, workspace, projectId] as const);
}

/**
 * Check whether an event or interval [startDate, endDate] overlaps [dateFrom, dateTo].
 */
export function matchesDateWindow(
  startDate: string | null | undefined,
  endDate: string | null | undefined,
  dateFrom: string,
  dateTo: string
): boolean {
  if (!dateFrom && !dateTo) return true;
  const start = startDate || endDate;
  const end = endDate || startDate;
  if (!start || !end) return false;
  if (dateFrom && end < dateFrom) return false;
  if (dateTo && start > dateTo) return false;
  return true;
}

export function edgeMatchesDateWindow(
  edge: ExplorerEdge,
  sourceNode: ExplorerNode,
  targetNode: ExplorerNode,
  dateFrom: string,
  dateTo: string
): boolean {
  if (!dateFrom && !dateTo) return true;
  const start = edge.date_start ?? edge.date ?? targetNode.date_start ?? targetNode.date ?? sourceNode.date_start ?? sourceNode.date;
  const end = edge.date_end ?? edge.date ?? targetNode.date_end ?? targetNode.date ?? sourceNode.date_end ?? sourceNode.date;
  return matchesDateWindow(start, end, dateFrom, dateTo);
}

const NEIGHBOR_TYPE_PRIORITY: Record<ExplorerNodeType, number> = {
  pr: 0,
  issue: 1,
  theme: 2,
  person: 3,
  commit: 4,
  file: 5,
};

const BASE_PER_TYPE_LIMIT: Record<ExplorerNodeType, number> = {
  pr: 10,
  issue: 10,
  theme: 10,
  person: 10,
  commit: 8,
  file: 6,
};

/**
 * Allocate visible non-commit neighbors fairly by entity type so PRs, Issues, and People
 * are never crowded out when a node touches many Themes or Files.
 */
export function allocateDirectNeighbors<T extends { node: ExplorerNode }>(
  nonCommitNeighbors: T[],
  extraLimit = 0
): { visible: T[]; hiddenCount: number } {
  const buckets = new Map<ExplorerNodeType, T[]>();
  for (const item of nonCommitNeighbors) {
    const t = item.node.type;
    const arr = buckets.get(t) ?? [];
    arr.push(item);
    buckets.set(t, arr);
  }

  const orderedTypes = [...buckets.keys()].sort(
    (a, b) => NEIGHBOR_TYPE_PRIORITY[a] - NEIGHBOR_TYPE_PRIORITY[b]
  );

  const visible: T[] = [];
  let hiddenCount = 0;
  for (const t of orderedTypes) {
    const arr = buckets.get(t)!;
    const cap = BASE_PER_TYPE_LIMIT[t] + extraLimit;
    visible.push(...arr.slice(0, cap));
    if (arr.length > cap) {
      hiddenCount += arr.length - cap;
    }
  }

  return { visible, hiddenCount };
}

/**
 * Filter Timeline periods cleanly by theme and contributor, ensuring related PRs,
 * related issues, commit counts, and dates reflect only matching commits.
 */
export function filterTimelineItemsBySelection(
  items: TimelineItem[],
  selectedTheme: string,
  selectedPerson: string
): TimelineItem[] {
  const isFiltered = selectedTheme !== "all" || selectedPerson !== "all";
  const result: TimelineItem[] = [];

  for (const item of items) {
    if (item.kind === "gap") {
      result.push(item);
      continue;
    }

    const nextThemes = item.themes
      .filter((card) => selectedTheme === "all" || card.theme_id === selectedTheme)
      .map((card) => {
        if (selectedPerson === "all") return card;
        const matchingCommits = card.commits.filter((c) => c.author_id === selectedPerson);
        if (matchingCommits.length === 0) return null;

        const dates = matchingCommits.map((c) => c.committed_at.slice(0, 10)).sort();
        const linkedPrNums = new Set(
          matchingCommits.flatMap((c) => c.linked_pr_numbers ?? [])
        );
        const linkedIssueKeys = new Set(
          matchingCommits.flatMap((c) => c.linked_issue_keys ?? [])
        );
        const isSubset = matchingCommits.length < card.commits.length;
        const personName = matchingCommits[0]?.author_name ?? "Selected contributor";

        return {
          ...card,
          commits: matchingCommits,
          commit_count: matchingCommits.length,
          date_start: dates[0] ?? card.date_start,
          date_end: dates[dates.length - 1] ?? card.date_end,
          people: card.people.filter((p) => p.id === selectedPerson),
          related_prs: card.related_prs.filter((pr) => linkedPrNums.has(pr.number)),
          related_issues: card.related_issues.filter((iss) =>
            linkedIssueKeys.has(iss.issue_key)
          ),
          summary: isSubset
            ? matchingCommits.length === 1
              ? matchingCommits[0].first_line
              : `${matchingCommits.length} commits by ${personName} in this area.`
            : card.summary,
        };
      })
      .filter((card): card is NonNullable<typeof card> => card !== null);

    if (nextThemes.length === 0) continue;

    const periodCommitCount = nextThemes.reduce((acc, card) => acc + card.commit_count, 0);
    const nextPeriod: TimelinePeriodItem = {
      ...item,
      commit_count: periodCommitCount,
      themes: nextThemes,
    };
    result.push(nextPeriod);
  }

  if (!isFiltered) return result;

  const cleaned: TimelineItem[] = [];
  for (const item of result) {
    if (item.kind === "gap") {
      if (cleaned.length > 0 && cleaned[cleaned.length - 1].kind !== "gap") {
        cleaned.push(item);
      }
    } else {
      cleaned.push(item);
    }
  }
  if (cleaned.length > 0 && cleaned[cleaned.length - 1].kind === "gap") {
    cleaned.pop();
  }
  return cleaned;
}
