"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import {
  ArrowLeft,
  ChevronDown,
  ChevronRight,
  ExternalLink,
  Filter,
  Focus,
  Layers,
  ListTree,
  Network,
  Plus,
  RotateCcw,
  Search,
  Sparkles,
  Users,
  X,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import type {
  ExplorerEdge,
  ExplorerNode,
  ExplorerNodeType,
  ProjectExplorerResponse,
} from "@/lib/graph-api";
import {
  allocateDirectNeighbors,
  edgeMatchesDateWindow,
  matchesDateWindow,
} from "@/lib/insight-filters";
import { getThemeAccent } from "@/lib/theme-palette";
import { cn } from "@/lib/utils";

interface GraphExplorerViewProps {
  explorer: ProjectExplorerResponse;
  onOpenPeople?: () => void;
  onOpenTimeline?: () => void;
  onFetchSubgraph?: (opts: {
    focusId?: string;
    q?: string;
    full?: boolean;
  }) => Promise<ProjectExplorerResponse>;
}

const NODE_TYPE_META: Record<
  ExplorerNodeType,
  {
    label: string;
    singular: string;
    colorVar: string;
    softBgVar: string;
    shapeName: string;
  }
> = {
  person: {
    label: "People",
    singular: "Person",
    colorVar: "var(--theme-cobalt)",
    softBgVar: "var(--theme-cobalt-soft)",
    shapeName: "Circle",
  },
  theme: {
    label: "Themes",
    singular: "Theme",
    colorVar: "var(--theme-teal)",
    softBgVar: "var(--theme-teal-soft)",
    shapeName: "Hexagon",
  },
  pr: {
    label: "Pull Requests",
    singular: "Pull Request",
    colorVar: "var(--theme-forest)",
    softBgVar: "var(--theme-forest-soft)",
    shapeName: "Rounded square",
  },
  commit: {
    label: "Commits",
    singular: "Commit",
    colorVar: "var(--theme-indigo)",
    softBgVar: "var(--theme-indigo-soft)",
    shapeName: "Diamond",
  },
  issue: {
    label: "Issues",
    singular: "Issue",
    colorVar: "var(--theme-crimson)",
    softBgVar: "var(--theme-crimson-soft)",
    shapeName: "Octagon",
  },
  file: {
    label: "Files",
    singular: "File",
    colorVar: "var(--theme-amber)",
    softBgVar: "var(--theme-amber-soft)",
    shapeName: "Folded page",
  },
};

const TYPE_ORDER: ExplorerNodeType[] = ["person", "theme", "pr", "commit", "issue", "file"];
const INITIAL_OVERVIEW_LIMIT = 6;
const DEFAULT_CHILDREN_LIMIT = 8;
const DEFAULT_COMMIT_EXPAND_LIMIT = 8;

function getNodeVisualTokens(node: ExplorerNode): { colorVar: string; softBgVar: string } {
  if (node.type === "theme") {
    const tid = typeof node.meta.theme_id === "string" ? node.meta.theme_id : node.id.replace("theme:", "");
    return getThemeAccent(tid);
  }
  const meta = NODE_TYPE_META[node.type];
  return { colorVar: meta.colorVar, softBgVar: meta.softBgVar };
}

/**
 * Distinct SVG geometric glyph for each of the 6 entity types so nodes remain
 * clearly distinguishable by both shape and color.
 */
function EntityShapeGlyph({
  type,
  color,
  size = 18,
  grouped = false,
}: {
  type: ExplorerNodeType;
  color: string;
  size?: number;
  grouped?: boolean;
}) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden="true"
      className="shrink-0"
    >
      {type === "person" && (
        <circle cx="12" cy="12" r="8.5" fill={color} fillOpacity="0.16" stroke={color} strokeWidth="2" />
      )}
      {type === "theme" && (
        <polygon
          points="12,2.8 20,7.4 20,16.6 12,21.2 4,16.6 4,7.4"
          fill={color}
          fillOpacity="0.16"
          stroke={color}
          strokeWidth="2"
          strokeLinejoin="round"
        />
      )}
      {type === "pr" && (
        <rect
          x="4"
          y="4"
          width="16"
          height="16"
          rx="4.5"
          fill={color}
          fillOpacity="0.16"
          stroke={color}
          strokeWidth="2"
        />
      )}
      {type === "commit" && (
        <>
          {grouped && (
            <polygon
              points="14,4.5 21.5,12 14,19.5 6.5,12"
              fill={color}
              fillOpacity="0.08"
              stroke={color}
              strokeWidth="1.5"
              strokeLinejoin="round"
            />
          )}
          <polygon
            points={grouped ? "10.5,4.5 18,12 10.5,19.5 3,12" : "12,3.2 20.8,12 12,20.8 3.2,12"}
            fill={color}
            fillOpacity="0.18"
            stroke={color}
            strokeWidth="2"
            strokeLinejoin="round"
          />
        </>
      )}
      {type === "issue" && (
        <polygon
          points="8.2,3.2 15.8,3.2 20.8,8.2 20.8,15.8 15.8,20.8 8.2,20.8 3.2,15.8 3.2,8.2"
          fill={color}
          fillOpacity="0.16"
          stroke={color}
          strokeWidth="2"
          strokeLinejoin="round"
        />
      )}
      {type === "file" && (
        <>
          <path
            d="M6 3.5h8.2L18.5 7.8V20.5H6z"
            fill={color}
            fillOpacity="0.16"
            stroke={color}
            strokeWidth="2"
            strokeLinejoin="round"
          />
          <path d="M14 3.5V8h4.5" stroke={color} strokeWidth="1.75" strokeLinejoin="round" />
        </>
      )}
    </svg>
  );
}

interface TreeNeighbor {
  node: ExplorerNode;
  edge: ExplorerEdge;
  relationLabel: string;
}

type LayoutItemKind =
  | { kind: "node"; node: ExplorerNode; hiddenChildrenCount: number; totalChildrenCount: number }
  | {
      kind: "commit-cluster";
      clusterKey: string;
      parentId: string;
      relationLabel: string;
      commits: TreeNeighbor[];
    }
  | {
      kind: "show-more";
      limitKey: string;
      remainingCount: number;
      parentId: string;
    };

interface LayoutNodeBox {
  id: string;
  depth: number;
  x: number;
  y: number;
  width: number;
  height: number;
  item: LayoutItemKind;
}

interface LayoutEdgeLine {
  id: string;
  sourceId: string;
  targetId: string;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  relationLabel: string;
  date: string | null;
}

const CARD_W = 248;
const CARD_H = 72;
const COL_GAP = 104;
const ROW_GAP = 18;
const MARGIN_X = 28;
const MARGIN_Y = 28;

export function GraphExplorerView({
  explorer,
  onOpenPeople,
  onOpenTimeline,
  onFetchSubgraph,
}: GraphExplorerViewProps) {
  const prefersReducedMotion = useReducedMotion();

  const [search, setSearch] = useState("");
  const [enabledTypes, setEnabledTypes] = useState<Set<ExplorerNodeType>>(
    () => new Set(TYPE_ORDER)
  );
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");

  const [focusId, setFocusId] = useState<string | null>(null);
  const [history, setHistory] = useState<string[]>([]);
  const [expandedNodeIds, setExpandedNodeIds] = useState<Set<string>>(() => new Set());
  const [expandedCommitClusters, setExpandedCommitClusters] = useState<Set<string>>(
    () => new Set()
  );
  const [visibleLimits, setVisibleLimits] = useState<Record<string, number>>({});

  const [overviewThemeLimit, setOverviewThemeLimit] = useState(INITIAL_OVERVIEW_LIMIT);
  const [overviewPersonLimit, setOverviewPersonLimit] = useState(INITIAL_OVERVIEW_LIMIT);
  const [searchResultLimit, setSearchResultLimit] = useState(12);

  const [panelTarget, setPanelTarget] = useState<
    | { kind: "node"; nodeId: string }
    | {
        kind: "commit-cluster";
        clusterKey: string;
        parentLabel: string;
        relationLabel: string;
        commitIds: string[];
      }
    | null
  >(null);

  const [viewMode, setViewMode] = useState<"map" | "list">("map");
  const [zoom, setZoom] = useState(1);
  const [hoveredEdgeId, setHoveredEdgeId] = useState<string | null>(null);
  const [liveStatus, setLiveStatus] = useState("");

  const searchInputRef = useRef<HTMLInputElement | null>(null);
  const [extraNodes, setExtraNodes] = useState<ExplorerNode[]>([]);
  const [extraEdges, setExtraEdges] = useState<ExplorerEdge[]>([]);
  const [loadedFull, setLoadedFull] = useState(false);
  const [loadingSubgraph, setLoadingSubgraph] = useState(false);
  const fetchedFocusRef = useRef<Set<string>>(new Set());
  const fetchedQueriesRef = useRef<Set<string>>(new Set());

  const mergePayload = (sub: ProjectExplorerResponse, markFull = false) => {
    setExtraNodes((prev) => {
      const seen = new Map<string, ExplorerNode>();
      for (const n of prev) seen.set(n.id, n);
      for (const n of sub.nodes) seen.set(n.id, n);
      return Array.from(seen.values());
    });
    setExtraEdges((prev) => {
      const seen = new Map<string, ExplorerEdge>();
      for (const e of prev) seen.set(e.id, e);
      for (const e of sub.edges) seen.set(e.id, e);
      return Array.from(seen.values());
    });
    if (markFull) setLoadedFull(true);
  };

  // Switch cleanly to compact List mode on small screens by default if not focused
  useEffect(() => {
    if (typeof window !== "undefined" && window.innerWidth < 768) {
      setViewMode("list");
    }
  }, []);

  // Reset graph state when project changes
  useEffect(() => {
    setFocusId(null);
    setHistory([]);
    setExpandedNodeIds(new Set());
    setExpandedCommitClusters(new Set());
    setVisibleLimits({});
    setPanelTarget(null);
    setSearch("");
    setDateFrom("");
    setDateTo("");
    setEnabledTypes(new Set(TYPE_ORDER));
    setOverviewThemeLimit(INITIAL_OVERVIEW_LIMIT);
    setOverviewPersonLimit(INITIAL_OVERVIEW_LIMIT);
    setZoom(1);
    setExtraNodes([]);
    setExtraEdges([]);
    setLoadedFull(false);
    fetchedFocusRef.current = new Set();
    fetchedQueriesRef.current = new Set();
  }, [explorer.project_id]);

  // Escape key closes the inspector side panel cleanly (non-modal inspector behavior)
  useEffect(() => {
    if (!panelTarget) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setPanelTarget(null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [panelTarget]);

  const mergedNodes = useMemo(() => {
    if (extraNodes.length === 0) return explorer.nodes;
    const map = new Map<string, ExplorerNode>();
    for (const n of explorer.nodes) map.set(n.id, n);
    for (const n of extraNodes) map.set(n.id, n);
    return Array.from(map.values());
  }, [explorer.nodes, extraNodes]);

  const mergedEdges = useMemo(() => {
    if (extraEdges.length === 0) return explorer.edges;
    const map = new Map<string, ExplorerEdge>();
    for (const e of explorer.edges) map.set(e.id, e);
    for (const e of extraEdges) map.set(e.id, e);
    return Array.from(map.values());
  }, [explorer.edges, extraEdges]);

  const nodeMap = useMemo(() => {
    const m = new Map<string, ExplorerNode>();
    for (const n of mergedNodes) m.set(n.id, n);
    return m;
  }, [mergedNodes]);

  // Filtered adjacency map respecting Type & Date filters (plus keeping current root reachable)
  const adjacency = useMemo(() => {
    const map = new Map<string, TreeNeighbor[]>();
    for (const edge of mergedEdges) {
      const src = nodeMap.get(edge.source);
      const tgt = nodeMap.get(edge.target);
      if (!src || !tgt) continue;
      if (!edgeMatchesDateWindow(edge, src, tgt, dateFrom, dateTo)) continue;

      if (enabledTypes.has(tgt.type) || tgt.id === focusId) {
        const list = map.get(src.id) ?? [];
        list.push({ node: tgt, edge, relationLabel: edge.label });
        map.set(src.id, list);
      }
      if (enabledTypes.has(src.type) || src.id === focusId) {
        const list = map.get(tgt.id) ?? [];
        list.push({ node: src, edge, relationLabel: edge.label });
        map.set(tgt.id, list);
      }
    }
    return map;
  }, [mergedEdges, nodeMap, dateFrom, dateTo, enabledTypes, focusId]);

  const overviewThemes = useMemo(() => {
    return explorer.overview.theme_ids
      .map((id) => nodeMap.get(id))
      .filter((n): n is ExplorerNode =>
        Boolean(n && matchesDateWindow(n.date_start ?? n.date, n.date_end ?? n.date, dateFrom, dateTo))
      );
  }, [explorer.overview.theme_ids, nodeMap, dateFrom, dateTo]);

  const overviewPeople = useMemo(() => {
    return explorer.overview.person_ids
      .map((id) => nodeMap.get(id))
      .filter((n): n is ExplorerNode =>
        Boolean(n && matchesDateWindow(n.date_start ?? n.date, n.date_end ?? n.date, dateFrom, dateTo))
      );
  }, [explorer.overview.person_ids, nodeMap, dateFrom, dateTo]);

  // Debounced server-side search when large repo graph is initially sliced
  useEffect(() => {
    const q = search.trim();
    if (!explorer.truncated || loadedFull || !onFetchSubgraph || q.length < 2) return;
    const norm = q.toLowerCase();
    if (fetchedQueriesRef.current.has(norm)) return;
    const timer = window.setTimeout(() => {
      fetchedQueriesRef.current.add(norm);
      setLoadingSubgraph(true);
      onFetchSubgraph({ q })
        .then((res) => mergePayload(res))
        .catch(() => {
          fetchedQueriesRef.current.delete(norm);
        })
        .finally(() => setLoadingSubgraph(false));
    }, 260);
    return () => window.clearTimeout(timer);
  }, [search, explorer.truncated, loadedFull, onFetchSubgraph]);

  const searchMatches = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return [];
    return mergedNodes
      .filter((n) => {
        if (!enabledTypes.has(n.type)) return false;
        if (!matchesDateWindow(n.date_start ?? n.date, n.date_end ?? n.date, dateFrom, dateTo)) return false;
        return (
          n.label.toLowerCase().includes(q) ||
          n.subtitle.toLowerCase().includes(q) ||
          NODE_TYPE_META[n.type].label.toLowerCase().includes(q)
        );
      })
      .slice(0, 60);
  }, [mergedNodes, search, enabledTypes, dateFrom, dateTo]);

  const focusNode = focusId ? nodeMap.get(focusId) ?? null : null;

  const ensureNeighborhoodLoaded = (nodeId: string) => {
    if (!explorer.truncated || loadedFull || !onFetchSubgraph) return;
    if (fetchedFocusRef.current.has(nodeId)) return;
    fetchedFocusRef.current.add(nodeId);
    setLoadingSubgraph(true);
    onFetchSubgraph({ focusId: nodeId })
      .then((res) => mergePayload(res))
      .catch(() => {
        fetchedFocusRef.current.delete(nodeId);
      })
      .finally(() => setLoadingSubgraph(false));
  };

  const selectFocusNode = (nodeId: string, pushHistory = true) => {
    if (pushHistory && focusId && focusId !== nodeId) {
      setHistory((prev) => [...prev.slice(-12), focusId]);
    }
    ensureNeighborhoodLoaded(nodeId);
    setFocusId(nodeId);
    setExpandedNodeIds(new Set());
    setExpandedCommitClusters(new Set());
    setVisibleLimits({});
    setPanelTarget({ kind: "node", nodeId });
    const targetNode = nodeMap.get(nodeId);
    if (targetNode) {
      setLiveStatus(`Focused on ${NODE_TYPE_META[targetNode.type].singular}: ${targetNode.label}`);
    }
  };

  const handleBack = () => {
    if (history.length === 0) return;
    const prevId = history[history.length - 1];
    setHistory((h) => h.slice(0, -1));
    setFocusId(prevId);
    setExpandedNodeIds(new Set());
    setExpandedCommitClusters(new Set());
    setVisibleLimits({});
    setPanelTarget({ kind: "node", nodeId: prevId });
  };

  const handleReset = (clearFocus = false) => {
    setExpandedNodeIds(new Set());
    setExpandedCommitClusters(new Set());
    setVisibleLimits({});
    setZoom(1);
    setHoveredEdgeId(null);
    if (clearFocus) {
      setFocusId(null);
      setHistory([]);
      setPanelTarget(null);
      setLiveStatus("Returned to themes and people overview.");
    } else if (focusId) {
      setPanelTarget({ kind: "node", nodeId: focusId });
      setLiveStatus("Reset graph zoom and collapsed expanded branches.");
    }
  };

  const toggleTypeFilter = (t: ExplorerNodeType) => {
    setEnabledTypes((prev) => {
      const next = new Set(prev);
      if (next.has(t)) {
        if (next.size === 1) return next; // Keep at least one active type
        next.delete(t);
      } else {
        next.add(t);
      }
      return next;
    });
  };

  // Build deterministic untangled tree layout around focusNode
  const layout = useMemo(() => {
    if (!focusNode) {
      return { boxes: [] as LayoutNodeBox[], edges: [] as LayoutEdgeLine[], width: 800, height: 320 };
    }

    const visited = new Set<string>([focusNode.id]);

    interface TreeBuildNode {
      id: string;
      item: LayoutItemKind;
      edgeFromParent: { relationLabel: string; date: string | null } | null;
      children: TreeBuildNode[];
      subtreeRows: number;
    }

    const buildChildren = (parentId: string, depth: number): { children: TreeBuildNode[]; hiddenCount: number; totalCount: number } => {
      const allNeighbors = (adjacency.get(parentId) ?? []).filter((n) => !visited.has(n.node.id));
      const nonCommits = allNeighbors.filter((n) => n.node.type !== "commit");
      const commits = allNeighbors.filter((n) => n.node.type === "commit");

      const children: TreeBuildNode[] = [];
      let hiddenCount = allNeighbors.length;
      const shouldShow = depth === 0 || expandedNodeIds.has(parentId);
      if (!shouldShow) {
        return { children: [], hiddenCount, totalCount: allNeighbors.length };
      }

      const limitKey = `neighbors:${parentId}`;
      const extraLimit = visibleLimits[limitKey] ?? 0;
      const { visible: visibleNonCommits, hiddenCount: hiddenNonCommitCount } =
        allocateDirectNeighbors(nonCommits, extraLimit);

      for (const n of visibleNonCommits) {
        visited.add(n.node.id);
      }

      // Group commits into ONE expandable cluster node when >= 2 commits exist
      const clusterKey = `commits:${parentId}`;
      if (commits.length >= 2) {
        if (!expandedCommitClusters.has(clusterKey)) {
          for (const c of commits) visited.add(c.node.id);
          const relLabel = commits[0].relationLabel;
          children.push({
            id: `cluster::${clusterKey}`,
            item: {
              kind: "commit-cluster",
              clusterKey,
              parentId,
              relationLabel: relLabel,
              commits,
            },
            edgeFromParent: { relationLabel: relLabel, date: commits[0].edge.date },
            children: [],
            subtreeRows: 1,
          });
        } else {
          const cLimit = DEFAULT_COMMIT_EXPAND_LIMIT + (visibleLimits[clusterKey] ?? 0);
          const visibleCommits = commits.slice(0, cLimit);
          for (const c of commits) visited.add(c.node.id);
          for (const c of visibleCommits) {
            const sub = buildChildren(c.node.id, depth + 1);
            children.push({
              id: c.node.id,
              item: {
                kind: "node",
                node: c.node,
                hiddenChildrenCount: sub.hiddenCount,
                totalChildrenCount: sub.totalCount,
              },
              edgeFromParent: { relationLabel: c.relationLabel, date: c.edge.date },
              children: sub.children,
              subtreeRows: Math.max(1, sub.children.reduce((s, ch) => s + ch.subtreeRows, 0)),
            });
          }
          if (commits.length > visibleCommits.length) {
            children.push({
              id: `more::${clusterKey}`,
              item: {
                kind: "show-more",
                limitKey: clusterKey,
                remainingCount: commits.length - visibleCommits.length,
                parentId,
              },
              edgeFromParent: { relationLabel: "more commits", date: null },
              children: [],
              subtreeRows: 1,
            });
          }
        }
      } else if (commits.length === 1) {
        const c = commits[0];
        visited.add(c.node.id);
        const sub = buildChildren(c.node.id, depth + 1);
        children.push({
          id: c.node.id,
          item: {
            kind: "node",
            node: c.node,
            hiddenChildrenCount: sub.hiddenCount,
            totalChildrenCount: sub.totalCount,
          },
          edgeFromParent: { relationLabel: c.relationLabel, date: c.edge.date },
          children: sub.children,
          subtreeRows: Math.max(1, sub.children.reduce((s, ch) => s + ch.subtreeRows, 0)),
        });
      }

      for (const n of visibleNonCommits) {
        const sub = buildChildren(n.node.id, depth + 1);
        children.push({
          id: n.node.id,
          item: {
            kind: "node",
            node: n.node,
            hiddenChildrenCount: sub.hiddenCount,
            totalChildrenCount: sub.totalCount,
          },
          edgeFromParent: { relationLabel: n.relationLabel, date: n.edge.date },
          children: sub.children,
          subtreeRows: Math.max(1, sub.children.reduce((s, ch) => s + ch.subtreeRows, 0)),
        });
      }

      if (hiddenNonCommitCount > 0) {
        children.push({
          id: `more::${limitKey}`,
          item: {
            kind: "show-more",
            limitKey,
            remainingCount: hiddenNonCommitCount,
            parentId,
          },
          edgeFromParent: { relationLabel: "more", date: null },
          children: [],
          subtreeRows: 1,
        });
      }

      hiddenCount = allNeighbors.length;
      return { children, hiddenCount, totalCount: allNeighbors.length };
    };

    const rootChildren = buildChildren(focusNode.id, 0);
    const rootTree: TreeBuildNode = {
      id: focusNode.id,
      item: {
        kind: "node",
        node: focusNode,
        hiddenChildrenCount: 0,
        totalChildrenCount: rootChildren.totalCount,
      },
      edgeFromParent: null,
      children: rootChildren.children,
      subtreeRows: Math.max(1, rootChildren.children.reduce((s, ch) => s + ch.subtreeRows, 0)),
    };

    const boxes: LayoutNodeBox[] = [];
    const lines: LayoutEdgeLine[] = [];
    let maxDepth = 0;

    const placeNode = (tNode: TreeBuildNode, depth: number, startRow: number): { centerY: number } => {
      maxDepth = Math.max(maxDepth, depth);
      const x = MARGIN_X + depth * (CARD_W + COL_GAP);
      const h = tNode.item.kind === "show-more" ? 44 : CARD_H;

      let centerY: number;
      if (tNode.children.length === 0) {
        centerY = MARGIN_Y + startRow * (CARD_H + ROW_GAP) + CARD_H / 2;
      } else {
        let cursorRow = startRow;
        const childCenters: { child: TreeBuildNode; centerY: number }[] = [];
        for (const ch of tNode.children) {
          const placed = placeNode(ch, depth + 1, cursorRow);
          childCenters.push({ child: ch, centerY: placed.centerY });
          cursorRow += ch.subtreeRows;
        }
        centerY = (childCenters[0].centerY + childCenters[childCenters.length - 1].centerY) / 2;

        for (const cc of childCenters) {
          const edgeInfo = cc.child.edgeFromParent;
          lines.push({
            id: `${tNode.id}-->${cc.child.id}`,
            sourceId: tNode.id,
            targetId: cc.child.id,
            x1: x + CARD_W,
            y1: centerY,
            x2: MARGIN_X + (depth + 1) * (CARD_W + COL_GAP),
            y2: cc.centerY,
            relationLabel: edgeInfo?.relationLabel ?? "connected",
            date: edgeInfo?.date ?? null,
          });
        }
      }

      boxes.push({
        id: tNode.id,
        depth,
        x,
        y: centerY - h / 2,
        width: CARD_W,
        height: h,
        item: tNode.item,
      });

      return { centerY };
    };

    placeNode(rootTree, 0, 0);

    const width = Math.max(760, MARGIN_X * 2 + (maxDepth + 1) * CARD_W + maxDepth * COL_GAP);
    const height = Math.max(300, MARGIN_Y * 2 + rootTree.subtreeRows * (CARD_H + ROW_GAP) - ROW_GAP);
    return { boxes, edges: lines, width, height };
  }, [focusNode, adjacency, expandedNodeIds, expandedCommitClusters, visibleLimits]);

  const activePanelNode =
    panelTarget?.kind === "node" ? nodeMap.get(panelTarget.nodeId) ?? null : null;

  const panelDirectConnections = useMemo(() => {
    if (!activePanelNode) return [];
    const items = adjacency.get(activePanelNode.id) ?? [];
    // Sort by type order then newest date
    return [...items].sort((a, b) => {
      const ta = TYPE_ORDER.indexOf(a.node.type);
      const tb = TYPE_ORDER.indexOf(b.node.type);
      if (ta !== tb) return ta - tb;
      return (b.node.date ?? "").localeCompare(a.node.date ?? "");
    });
  }, [activePanelNode, adjacency]);

  const toggleExpandNode = (nodeId: string) => {
    const willExpand = !expandedNodeIds.has(nodeId);
    if (willExpand) {
      ensureNeighborhoodLoaded(nodeId);
    }
    setExpandedNodeIds((prev) => {
      const next = new Set(prev);
      if (next.has(nodeId)) next.delete(nodeId);
      else next.add(nodeId);
      return next;
    });
  };

  const toggleExpandCommits = (clusterKey: string) => {
    setExpandedCommitClusters((prev) => {
      const next = new Set(prev);
      if (next.has(clusterKey)) next.delete(clusterKey);
      else next.add(clusterKey);
      return next;
    });
  };

  const showMoreForKey = (limitKey: string) => {
    setVisibleLimits((prev) => ({
      ...prev,
      [limitKey]: (prev[limitKey] ?? 0) + DEFAULT_CHILDREN_LIMIT,
    }));
  };

  const hoveredEdge = useMemo(
    () => layout.edges.find((e) => e.id === hoveredEdgeId) ?? null,
    [layout.edges, hoveredEdgeId]
  );

  return (
    <div className="space-y-5">
      {/* Header & Search + Filters Card */}
      <Card>
        <CardContent className="p-5 sm:p-6 space-y-4">
          <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
            <div className="space-y-1">
              <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-primary">
                <Network className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Connection Explorer</span>
              </div>
              <p className="text-sm text-muted-foreground">
                Search or pick a theme or contributor to trace direct connections step by step — using merged identities and real links only.
              </p>
            </div>

            {/* Search Box */}
            <div className="relative w-full lg:w-96">
              <Search
                className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground"
                aria-hidden="true"
              />
              <input
                ref={searchInputRef}
                type="search"
                value={search}
                onChange={(e) => {
                  setSearch(e.target.value);
                  setSearchResultLimit(12);
                }}
                placeholder="Search people, themes, PRs, commits, issues, files..."
                aria-label="Search repository entities"
                className="h-10 w-full rounded-xl border border-border bg-background pl-9 pr-8 text-sm text-foreground placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              />
              {search && (
                <button
                  type="button"
                  onClick={() => setSearch("")}
                  aria-label="Clear search"
                  className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded p-1 text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                >
                  <X className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              )}
            </div>
          </div>

          {/* Type Filters + Date Range Filters */}
          <div className="flex flex-col xl:flex-row xl:items-center justify-between gap-3 pt-1 border-t border-border/60">
            <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Filter by entity type">
              <span className="inline-flex items-center gap-1 text-xs font-medium text-muted-foreground mr-1">
                <Filter className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Show:</span>
              </span>
              {TYPE_ORDER.map((t) => {
                const meta = NODE_TYPE_META[t];
                const active = enabledTypes.has(t);
                const count = explorer.counts[t];
                return (
                  <button
                    key={t}
                    type="button"
                    aria-pressed={active}
                    onClick={() => toggleTypeFilter(t)}
                    className={cn(
                      "inline-flex min-h-[30px] items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                      active
                        ? "border-border bg-card text-foreground shadow-2xs"
                        : "border-transparent bg-secondary/50 text-muted-foreground opacity-65 hover:opacity-100"
                    )}
                    title={`${meta.label} (${meta.shapeName})`}
                  >
                    <EntityShapeGlyph type={t} color={meta.colorVar} size={14} />
                    <span>{meta.label}</span>
                    <span className="text-[11px] text-muted-foreground">{count}</span>
                  </button>
                );
              })}
            </div>

            <div className="flex flex-wrap items-center gap-2 text-xs">
              <label className="inline-flex items-center gap-1.5 text-muted-foreground">
                <span>From</span>
                <input
                  type="date"
                  value={dateFrom}
                  min={explorer.min_date ?? undefined}
                  max={dateTo || explorer.max_date || undefined}
                  onChange={(e) => setDateFrom(e.target.value)}
                  className="h-8 rounded-lg border border-border bg-background px-2 text-xs text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                />
              </label>
              <label className="inline-flex items-center gap-1.5 text-muted-foreground">
                <span>To</span>
                <input
                  type="date"
                  value={dateTo}
                  min={dateFrom || explorer.min_date || undefined}
                  max={explorer.max_date ?? undefined}
                  onChange={(e) => setDateTo(e.target.value)}
                  className="h-8 rounded-lg border border-border bg-background px-2 text-xs text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                />
              </label>
              {(dateFrom || dateTo) && (
                <button
                  type="button"
                  onClick={() => {
                    setDateFrom("");
                    setDateTo("");
                  }}
                  className="rounded-lg px-2 py-1 text-xs font-medium text-primary hover:bg-primary/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                >
                  Clear dates
                </button>
              )}
            </div>
          </div>

          {/* Shape & Color Legend */}
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-[11px] text-muted-foreground pt-1">
            <span className="font-semibold text-foreground/80">Legend:</span>
            {TYPE_ORDER.map((t) => {
              const meta = NODE_TYPE_META[t];
              return (
                <span key={`legend-${t}`} className="inline-flex items-center gap-1.5">
                  <EntityShapeGlyph type={t} color={meta.colorVar} size={13} />
                  <span>
                    {meta.singular} <span className="opacity-75">({meta.shapeName})</span>
                  </span>
                </span>
              );
            })}
          </div>

          {explorer.truncated && !loadedFull && (
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 rounded-xl border border-primary/25 bg-primary/5 px-3.5 py-2.5 text-xs">
              <div className="flex items-center gap-2 text-foreground">
                <Sparkles className="h-3.5 w-3.5 shrink-0 text-primary" aria-hidden="true" />
                <span>
                  <strong>Large repository fast mode:</strong>{" "}
                  showing {mergedNodes.length.toLocaleString()} key entities ({explorer.counts.commit.toLocaleString()} total commits indexed). Click any item or search to load its complete neighborhood
                  {loadingSubgraph ? " (fetching neighborhood...)" : ""}.
                </span>
              </div>
              {onFetchSubgraph && (
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={loadingSubgraph}
                  onClick={() => {
                    setLoadingSubgraph(true);
                    onFetchSubgraph({ full: true })
                      .then((res) => {
                        mergePayload(res, true);
                        setLiveStatus("Loaded complete repository connection graph.");
                      })
                      .finally(() => setLoadingSubgraph(false));
                  }}
                  className="shrink-0 h-7 text-xs"
                >
                  Load Full Graph
                </Button>
              )}
            </div>
          )}
        </CardContent>
      </Card>

      {(explorer.uncertain_identity_matches?.length ?? 0) > 0 && (
        <Card className="border-[var(--theme-amber)]/35 bg-[var(--theme-amber-soft)]">
          <CardContent className="p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div className="text-xs sm:text-sm text-foreground">
              <strong className="font-semibold">
                {explorer.uncertain_identity_matches!.length}{" "}
                {explorer.uncertain_identity_matches!.length === 1
                  ? "possible duplicate contributor identity"
                  : "possible duplicate contributor identities"}
              </strong>{" "}
              not yet merged ({explorer.uncertain_identity_matches![0].primary_name} vs{" "}
              {explorer.uncertain_identity_matches![0].secondary_name}). Review matches to combine their commits and themes here.
            </div>
            {onOpenPeople && (
              <Button size="sm" variant="outline" onClick={onOpenPeople} className="shrink-0">
                Review on People
              </Button>
            )}
          </CardContent>
        </Card>
      )}

      {/* Instant Search Results Drawer when user is searching */}
      {search.trim().length > 0 && (
        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="text-sm font-semibold">
              Matching items ({searchMatches.length}
              {searchMatches.length >= 60 ? "+" : ""})
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            {searchMatches.length === 0 ? (
              <p className="text-sm text-muted-foreground">
                No matching items found under the current type and date filters.
              </p>
            ) : (
              <>
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2.5">
                  {searchMatches.slice(0, searchResultLimit).map((node) => {
                    const tokens = getNodeVisualTokens(node);
                    return (
                      <button
                        key={node.id}
                        type="button"
                        onClick={() => {
                          selectFocusNode(node.id);
                          setSearch("");
                        }}
                        className="flex items-start gap-2.5 rounded-xl border border-border/80 bg-card p-3 text-left transition-colors hover:border-primary/40 hover:bg-primary/5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                      >
                        <EntityShapeGlyph type={node.type} color={tokens.colorVar} size={18} />
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center justify-between gap-2">
                            <span
                              className="text-[10px] font-semibold uppercase tracking-wider"
                              style={{ color: tokens.colorVar }}
                            >
                              {NODE_TYPE_META[node.type].singular}
                            </span>
                            {node.date && (
                              <span className="text-[10px] text-muted-foreground shrink-0">
                                {node.date}
                              </span>
                            )}
                          </div>
                          <div className="truncate text-sm font-medium text-foreground">
                            {node.label}
                          </div>
                          <div className="truncate text-xs text-muted-foreground">
                            {node.subtitle}
                          </div>
                        </div>
                      </button>
                    );
                  })}
                </div>
                {searchMatches.length > searchResultLimit && (
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => setSearchResultLimit((n) => n + 12)}
                  >
                    Show more ({searchMatches.length - searchResultLimit} remaining)
                  </Button>
                )}
              </>
            )}
          </CardContent>
        </Card>
      )}

      {/* Initial Starting Screen: Small Overview of Themes & People */}
      {!focusNode ? (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
          {/* Themes Overview Card */}
          <Card>
            <CardHeader className="pb-3 flex flex-row items-center justify-between">
              <div className="space-y-0.5">
                <CardTitle className="text-base font-semibold flex items-center gap-2">
                  <Sparkles className="h-4 w-4 text-[var(--theme-teal)]" aria-hidden="true" />
                  <span>Feature Themes</span>
                </CardTitle>
                <p className="text-xs text-muted-foreground">
                  Select a theme to inspect which people, PRs, commits, and files belong to it.
                </p>
              </div>
              {onOpenTimeline && (
                <Button size="sm" variant="ghost" onClick={onOpenTimeline} className="text-xs">
                  Timeline
                </Button>
              )}
            </CardHeader>
            <CardContent className="space-y-2.5">
              {overviewThemes.length === 0 ? (
                <p className="text-sm text-muted-foreground py-4">
                  No classified themes match the selected date range. Try picking a contributor or clearing date filters.
                </p>
              ) : (
                <>
                  {overviewThemes.slice(0, overviewThemeLimit).map((themeNode) => {
                    const tokens = getNodeVisualTokens(themeNode);
                    const commitCount = Number(themeNode.meta.commit_count ?? 0);
                    return (
                      <button
                        key={themeNode.id}
                        type="button"
                        onClick={() => selectFocusNode(themeNode.id, false)}
                        className="w-full flex items-center justify-between gap-3 rounded-xl border border-border/80 bg-background/60 p-3 text-left transition-colors hover:border-primary/40 hover:bg-primary/5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                      >
                        <div className="flex items-start gap-2.5 min-w-0">
                          <EntityShapeGlyph type="theme" color={tokens.colorVar} size={18} />
                          <div className="min-w-0">
                            <div className="font-medium text-sm text-foreground truncate">
                              {themeNode.label}
                            </div>
                            <div className="text-xs text-muted-foreground truncate">
                              {themeNode.subtitle} · {commitCount} {commitCount === 1 ? "commit" : "commits"}
                            </div>
                          </div>
                        </div>
                        <ChevronRight className="h-4 w-4 text-muted-foreground shrink-0" aria-hidden="true" />
                      </button>
                    );
                  })}
                  {overviewThemes.length > overviewThemeLimit && (
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => setOverviewThemeLimit((n) => n + 6)}
                    >
                      Show more ({overviewThemes.length - overviewThemeLimit} remaining)
                    </Button>
                  )}
                </>
              )}
            </CardContent>
          </Card>

          {/* People Overview Card (Merged Identities) */}
          <Card>
            <CardHeader className="pb-3 flex flex-row items-center justify-between">
              <div className="space-y-0.5">
                <CardTitle className="text-base font-semibold flex items-center gap-2">
                  <Users className="h-4 w-4 text-[var(--theme-cobalt)]" aria-hidden="true" />
                  <span>Contributors (Merged Identities)</span>
                </CardTitle>
                <p className="text-xs text-muted-foreground">
                  Select a contributor to explore their direct PRs, themes, issues, and commits.
                </p>
              </div>
              {onOpenPeople && (
                <Button size="sm" variant="ghost" onClick={onOpenPeople} className="text-xs">
                  People
                </Button>
              )}
            </CardHeader>
            <CardContent className="space-y-2.5">
              {overviewPeople.length === 0 ? (
                <p className="text-sm text-muted-foreground py-4">
                  No contributors recorded activity in the selected date range.
                </p>
              ) : (
                <>
                  {overviewPeople.slice(0, overviewPersonLimit).map((personNode) => {
                    const tokens = getNodeVisualTokens(personNode);
                    const isMerged = Boolean(personNode.meta.merged);
                    const active30 = Boolean(personNode.meta.active_last_30d);
                    return (
                      <button
                        key={personNode.id}
                        type="button"
                        onClick={() => selectFocusNode(personNode.id, false)}
                        className="w-full flex items-center justify-between gap-3 rounded-xl border border-border/80 bg-background/60 p-3 text-left transition-colors hover:border-primary/40 hover:bg-primary/5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                      >
                        <div className="flex items-start gap-2.5 min-w-0">
                          <EntityShapeGlyph type="person" color={tokens.colorVar} size={18} />
                          <div className="min-w-0">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="font-medium text-sm text-foreground truncate">
                                {personNode.label}
                              </span>
                              {isMerged && (
                                <span
                                  className="rounded-full px-1.5 py-0.5 text-[10px] font-medium"
                                  style={{
                                    backgroundColor: "var(--theme-cobalt-soft)",
                                    color: "var(--theme-cobalt)",
                                  }}
                                >
                                  Merged
                                </span>
                              )}
                              {active30 && (
                                <span
                                  className="rounded-full px-1.5 py-0.5 text-[10px] font-medium"
                                  style={{
                                    backgroundColor: "var(--theme-forest-soft)",
                                    color: "var(--theme-forest)",
                                  }}
                                >
                                  Active 30d
                                </span>
                              )}
                            </div>
                            <div className="text-xs text-muted-foreground truncate">
                              {personNode.subtitle}
                              {personNode.date ? ` · Last active ${personNode.date}` : ""}
                            </div>
                          </div>
                        </div>
                        <ChevronRight className="h-4 w-4 text-muted-foreground shrink-0" aria-hidden="true" />
                      </button>
                    );
                  })}
                  {overviewPeople.length > overviewPersonLimit && (
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => setOverviewPersonLimit((n) => n + 6)}
                    >
                      Show more ({overviewPeople.length - overviewPersonLimit} remaining)
                    </Button>
                  )}
                </>
              )}
            </CardContent>
          </Card>
        </div>
      ) : (
        /* Focused Connection View (Canvas + Side Panel + Controls) */
        <div className="space-y-4">
          {/* Toolbar: Back, Reset, Overview, Zoom, Map/List Switcher */}
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border bg-card px-4 py-2.5">
            <div
              role="toolbar"
              aria-label="Graph navigation and zoom controls"
              className="flex flex-wrap items-center gap-1.5"
            >
              <Button
                size="sm"
                variant="outline"
                aria-disabled={history.length === 0}
                onClick={() => {
                  if (history.length > 0) handleBack();
                }}
                className={cn(history.length === 0 && "opacity-45 cursor-not-allowed")}
                title="Go back to the previous item"
              >
                <ArrowLeft className="h-3.5 w-3.5 mr-1.5" aria-hidden="true" />
                Back
              </Button>
              <Button
                size="sm"
                variant="outline"
                onClick={() => handleReset(false)}
                title="Reset zoom and collapse expanded branches"
              >
                <RotateCcw className="h-3.5 w-3.5 mr-1.5" aria-hidden="true" />
                Reset
              </Button>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => handleReset(true)}
                title="Return to themes and people overview"
              >
                All themes &amp; people
              </Button>

              <span role="separator" aria-orientation="vertical" className="mx-1 h-5 w-px bg-border" />

              {viewMode === "map" && (
                <div role="group" aria-label="Zoom controls" className="inline-flex items-center gap-1">
                  <Button
                    size="sm"
                    variant="outline"
                    aria-label="Zoom out"
                    title="Zoom out"
                    onClick={() => setZoom((z) => Math.max(0.55, Number((z - 0.15).toFixed(2))))}
                  >
                    <ZoomOut className="h-3.5 w-3.5" aria-hidden="true" />
                  </Button>
                  <span className="min-w-[46px] text-center text-xs font-mono text-muted-foreground">
                    {Math.round(zoom * 100)}%
                  </span>
                  <Button
                    size="sm"
                    variant="outline"
                    aria-label="Zoom in"
                    title="Zoom in"
                    onClick={() => setZoom((z) => Math.min(1.5, Number((z + 0.15).toFixed(2))))}
                  >
                    <ZoomIn className="h-3.5 w-3.5" aria-hidden="true" />
                  </Button>
                </div>
              )}
            </div>

            <div className="flex items-center gap-2">
              <div
                role="group"
                aria-label="Graph layout mode"
                className="inline-flex rounded-xl border bg-secondary/40 p-0.5"
              >
                <button
                  type="button"
                  aria-pressed={viewMode === "map"}
                  onClick={() => setViewMode("map")}
                  className={cn(
                    "inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                    viewMode === "map"
                      ? "bg-card text-foreground shadow-2xs"
                      : "text-muted-foreground hover:text-foreground"
                  )}
                >
                  <Network className="h-3.5 w-3.5" aria-hidden="true" />
                  Map
                </button>
                <button
                  type="button"
                  aria-pressed={viewMode === "list"}
                  onClick={() => setViewMode("list")}
                  className={cn(
                    "inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                    viewMode === "list"
                      ? "bg-card text-foreground shadow-2xs"
                      : "text-muted-foreground hover:text-foreground"
                  )}
                >
                  <ListTree className="h-3.5 w-3.5" aria-hidden="true" />
                  List
                </button>
              </div>
            </div>
          </div>

          {/* Screen-reader & hover relationship announcement bar */}
          <div className="flex flex-wrap items-center justify-between gap-2 px-1 text-xs text-muted-foreground">
            <p role="status" className="truncate">
              {hoveredEdge ? (
                <span>
                  Relationship: <strong className="text-foreground">{hoveredEdge.relationLabel}</strong>
                  {hoveredEdge.date ? ` (${hoveredEdge.date})` : ""}
                </span>
              ) : (
                liveStatus || `Showing direct connections for ${focusNode.label}. Hover any line to see its relationship.`
              )}
            </p>
          </div>

          {/* Main Workspace Grid: Canvas / List + Optional Side Details Panel */}
          <div
            className={cn(
              "grid gap-5 items-start",
              panelTarget ? "grid-cols-1 lg:grid-cols-[minmax(0,1fr)_360px]" : "grid-cols-1"
            )}
          >
            {/* Visual Map OR Mobile/Keyboard List View */}
            {viewMode === "map" ? (
              <Card className="overflow-hidden">
                <CardContent className="p-0 overflow-auto max-h-[680px]">
                  {layout.boxes.length === 1 ? (
                    <div className="py-16 px-6 text-center space-y-2">
                      <p className="text-sm font-medium text-foreground">
                        No direct connections match the active filters for &ldquo;{focusNode.label}&rdquo;.
                      </p>
                      <p className="text-xs text-muted-foreground">
                        Try enabling more entity types or clearing the date filter above.
                      </p>
                    </div>
                  ) : (
                    <div
                      className="relative origin-top-left"
                      style={{
                        width: Math.round(layout.width * zoom),
                        height: Math.round(layout.height * zoom),
                      }}
                    >
                      <div
                        className="relative origin-top-left"
                        style={{
                          width: layout.width,
                          height: layout.height,
                          transform: `scale(${zoom})`,
                        }}
                      >
                        {/* Clean Bezier Curve Layer + Hover Relationship Labels */}
                        <svg
                          width={layout.width}
                          height={layout.height}
                          className="absolute inset-0"
                          aria-label={`Connections diagram for ${focusNode.label}`}
                        >
                          {layout.edges.map((edge) => {
                            const isHovered = hoveredEdgeId === edge.id;
                            const midX = (edge.x1 + edge.x2) / 2;
                            const midY = (edge.y1 + edge.y2) / 2;
                            const ctrlX1 = edge.x1 + (edge.x2 - edge.x1) * 0.48;
                            const ctrlX2 = edge.x2 - (edge.x2 - edge.x1) * 0.48;
                            const d = `M ${edge.x1} ${edge.y1} C ${ctrlX1} ${edge.y1}, ${ctrlX2} ${edge.y2}, ${edge.x2} ${edge.y2}`;

                            return (
                              <g
                                key={edge.id}
                                tabIndex={0}
                                role="img"
                                aria-label={`Relationship: ${edge.relationLabel}`}
                                onMouseEnter={() => setHoveredEdgeId(edge.id)}
                                onMouseLeave={() => setHoveredEdgeId((cur) => (cur === edge.id ? null : cur))}
                                onFocus={() => setHoveredEdgeId(edge.id)}
                                onBlur={() => setHoveredEdgeId((cur) => (cur === edge.id ? null : cur))}
                                className="cursor-pointer focus:outline-none"
                              >
                                <path d={d} fill="none" stroke="transparent" strokeWidth={16} />
                                <path
                                  d={d}
                                  fill="none"
                                  stroke={isHovered ? "var(--theme-cobalt)" : "currentColor"}
                                  strokeOpacity={isHovered ? 0.95 : 0.25}
                                  strokeWidth={isHovered ? 2.5 : 1.5}
                                  className="transition-all duration-150"
                                />
                                {isHovered && (
                                  <g transform={`translate(${midX}, ${midY})`}>
                                    <rect
                                      x={-(edge.relationLabel.length * 4 + 14)}
                                      y={-12}
                                      width={edge.relationLabel.length * 8 + 28}
                                      height={24}
                                      rx={12}
                                      fill="hsl(var(--card))"
                                      stroke="var(--theme-cobalt)"
                                      strokeWidth={1.2}
                                    />
                                    <text
                                      textAnchor="middle"
                                      dominantBaseline="central"
                                      fontSize={11}
                                      fontWeight={600}
                                      fill="hsl(var(--foreground))"
                                    >
                                      {edge.relationLabel}
                                    </text>
                                  </g>
                                )}
                              </g>
                            );
                          })}
                        </svg>

                        {/* Interactive Node Layer */}
                        {layout.boxes.map((box) => {
                          if (box.item.kind === "show-more") {
                            const { limitKey, remainingCount } = box.item;
                            return (
                              <motion.div
                                key={box.id}
                                initial={prefersReducedMotion ? false : { opacity: 0, scale: 0.96 }}
                                animate={{ opacity: 1, scale: 1 }}
                                transition={prefersReducedMotion ? { duration: 0 } : { duration: 0.16 }}
                                style={{
                                  position: "absolute",
                                  left: box.x,
                                  top: box.y,
                                  width: box.width,
                                  height: box.height,
                                }}
                              >
                                <button
                                  type="button"
                                  onClick={() => showMoreForKey(limitKey)}
                                  className="h-full w-full rounded-xl border border-dashed border-border bg-secondary/40 px-3 text-xs font-medium text-primary hover:bg-primary/10 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                                >
                                  Show more (+{remainingCount} hidden)
                                </button>
                              </motion.div>
                            );
                          }

                          if (box.item.kind === "commit-cluster") {
                            const { clusterKey, parentId, relationLabel, commits } = box.item;
                            const parentNode = nodeMap.get(parentId);
                            const isSelected =
                              panelTarget?.kind === "commit-cluster" &&
                              panelTarget.clusterKey === clusterKey;
                            return (
                              <motion.div
                                key={box.id}
                                initial={prefersReducedMotion ? false : { opacity: 0, x: 8 }}
                                animate={{ opacity: 1, x: 0 }}
                                transition={prefersReducedMotion ? { duration: 0 } : { duration: 0.18 }}
                                style={{
                                  position: "absolute",
                                  left: box.x,
                                  top: box.y,
                                  width: box.width,
                                  height: box.height,
                                }}
                              >
                                <div
                                  className={cn(
                                    "h-full w-full rounded-2xl border bg-card px-3 py-2 flex items-center justify-between gap-2 shadow-2xs transition-colors",
                                    isSelected ? "border-primary ring-2 ring-primary/30" : "border-border"
                                  )}
                                >
                                  <button
                                    type="button"
                                    onClick={() =>
                                      setPanelTarget({
                                        kind: "commit-cluster",
                                        clusterKey,
                                        parentLabel: parentNode?.label ?? "Selection",
                                        relationLabel,
                                        commitIds: commits.map((c) => c.node.id),
                                      })
                                    }
                                    className="flex min-w-0 flex-1 items-center gap-2.5 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring rounded-lg"
                                  >
                                    <EntityShapeGlyph
                                      type="commit"
                                      color="var(--theme-indigo)"
                                      size={20}
                                      grouped
                                    />
                                    <div className="min-w-0">
                                      <div className="text-sm font-semibold text-foreground">
                                        {commits.length} commits
                                      </div>
                                      <div className="text-[11px] text-muted-foreground truncate">
                                        {relationLabel} · click to inspect
                                      </div>
                                    </div>
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => toggleExpandCommits(clusterKey)}
                                    aria-label={`Expand ${commits.length} commits`}
                                    title="Expand commit nodes on canvas"
                                    className="inline-flex h-7 shrink-0 items-center gap-0.5 rounded-lg border border-border bg-secondary/50 px-2 text-[11px] font-medium text-foreground hover:bg-primary hover:text-primary-foreground transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                                  >
                                    <Plus className="h-3 w-3" aria-hidden="true" />
                                    <span>Expand</span>
                                  </button>
                                </div>
                              </motion.div>
                            );
                          }

                          const { node, hiddenChildrenCount } = box.item;
                          const tokens = getNodeVisualTokens(node);
                          const isRoot = box.depth === 0;
                          const isExpanded = expandedNodeIds.has(node.id);
                          const isSelected =
                            panelTarget?.kind === "node" && panelTarget.nodeId === node.id;

                          return (
                            <motion.div
                              key={box.id}
                              initial={prefersReducedMotion ? false : { opacity: 0, x: 8 }}
                              animate={{ opacity: 1, x: 0 }}
                              transition={prefersReducedMotion ? { duration: 0 } : { duration: 0.18 }}
                              style={{
                                position: "absolute",
                                left: box.x,
                                top: box.y,
                                width: box.width,
                                height: box.height,
                              }}
                            >
                              <div
                                className={cn(
                                  "h-full w-full rounded-2xl border bg-card px-3 py-2 flex items-center justify-between gap-2 shadow-2xs transition-all",
                                  isRoot && "border-primary/70 ring-2 ring-primary/20",
                                  isSelected && !isRoot && "border-primary ring-2 ring-primary/25",
                                  !isSelected && !isRoot && "border-border hover:border-border/90"
                                )}
                              >
                                <button
                                  type="button"
                                  onClick={() => setPanelTarget({ kind: "node", nodeId: node.id })}
                                  className="flex min-w-0 flex-1 items-center gap-2.5 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring rounded-lg"
                                >
                                  <EntityShapeGlyph type={node.type} color={tokens.colorVar} size={20} />
                                  <div className="min-w-0 flex-1">
                                    <div className="flex items-center gap-1.5">
                                      <span
                                        className="text-[10px] font-semibold uppercase tracking-wider"
                                        style={{ color: tokens.colorVar }}
                                      >
                                        {NODE_TYPE_META[node.type].singular}
                                      </span>
                                      {isRoot && (
                                        <span className="rounded bg-primary/10 px-1 text-[9px] font-semibold text-primary">
                                          Focus
                                        </span>
                                      )}
                                    </div>
                                    <div className="truncate text-xs font-semibold text-foreground">
                                      {node.label}
                                    </div>
                                    <div className="truncate text-[11px] text-muted-foreground">
                                      {node.subtitle}
                                    </div>
                                  </div>
                                </button>

                                {!isRoot && hiddenChildrenCount > 0 && (
                                  <button
                                    type="button"
                                    aria-expanded={isExpanded}
                                    aria-label={
                                      isExpanded
                                        ? `Collapse connections for ${node.label}`
                                        : `Expand ${hiddenChildrenCount} connections for ${node.label}`
                                    }
                                    onClick={() => toggleExpandNode(node.id)}
                                    title={isExpanded ? "Collapse" : "Expand further"}
                                    className={cn(
                                      "inline-flex h-7 min-w-[28px] shrink-0 items-center justify-center rounded-lg border px-1.5 text-[11px] font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                                      isExpanded
                                        ? "border-primary bg-primary text-primary-foreground"
                                        : "border-border bg-secondary/50 text-foreground hover:bg-primary/10 hover:text-primary"
                                    )}
                                  >
                                    {isExpanded ? (
                                      <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                                    ) : (
                                      <span>+{hiddenChildrenCount}</span>
                                    )}
                                  </button>
                                )}
                              </div>
                            </motion.div>
                          );
                        })}
                      </div>
                    </div>
                  )}
                </CardContent>
              </Card>
            ) : (
              /* Accessible Keyboard & Mobile List View */
              <Card>
                <CardHeader className="pb-3">
                  <div className="flex items-center justify-between gap-2">
                    <button
                      type="button"
                      onClick={() => setPanelTarget({ kind: "node", nodeId: focusNode.id })}
                      className="flex items-center gap-2.5 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring rounded-lg"
                    >
                      <EntityShapeGlyph
                        type={focusNode.type}
                        color={getNodeVisualTokens(focusNode).colorVar}
                        size={20}
                      />
                      <div>
                        <div className="text-[11px] font-semibold uppercase tracking-wider text-primary">
                          Focused {NODE_TYPE_META[focusNode.type].singular}
                        </div>
                        <CardTitle className="text-base">{focusNode.label}</CardTitle>
                      </div>
                    </button>
                  </div>
                </CardHeader>
                <CardContent className="space-y-3">
                  <ListTreeConnections
                    parentId={focusNode.id}
                    adjacency={adjacency}
                    visited={new Set([focusNode.id])}
                    expandedNodeIds={expandedNodeIds}
                    expandedCommitClusters={expandedCommitClusters}
                    visibleLimits={visibleLimits}
                    onInspectNode={(id) => setPanelTarget({ kind: "node", nodeId: id })}
                    onInspectCluster={(clusterKey, parentLabel, relationLabel, commitIds) =>
                      setPanelTarget({
                        kind: "commit-cluster",
                        clusterKey,
                        parentLabel,
                        relationLabel,
                        commitIds,
                      })
                    }
                    onToggleExpandNode={toggleExpandNode}
                    onToggleExpandCommits={toggleExpandCommits}
                    onShowMore={showMoreForKey}
                    nodeMap={nodeMap}
                    depth={0}
                  />
                </CardContent>
              </Card>
            )}

            {/* Node Details Side Panel (Non-modal inspector) */}
            <AnimatePresence>
              {panelTarget && (
                <motion.aside
                  key={panelTarget.kind === "node" ? panelTarget.nodeId : panelTarget.clusterKey}
                  aria-label="Selected item details"
                  initial={prefersReducedMotion ? false : { opacity: 0, x: 12 }}
                  animate={{ opacity: 1, x: 0 }}
                  exit={prefersReducedMotion ? undefined : { opacity: 0, x: 12 }}
                  transition={prefersReducedMotion ? { duration: 0 } : { duration: 0.18, ease: "easeOut" }}
                >
                  <Card className="sticky top-4">
                    <CardHeader className="pb-3 flex flex-row items-start justify-between gap-2">
                      {panelTarget.kind === "node" && activePanelNode ? (
                        <div className="min-w-0 space-y-1">
                          <div className="flex items-center gap-2">
                            <EntityShapeGlyph
                              type={activePanelNode.type}
                              color={getNodeVisualTokens(activePanelNode).colorVar}
                              size={16}
                            />
                            <span
                              className="text-xs font-semibold uppercase tracking-wider"
                              style={{ color: getNodeVisualTokens(activePanelNode).colorVar }}
                            >
                              {NODE_TYPE_META[activePanelNode.type].singular}
                            </span>
                          </div>
                          <CardTitle className="text-base break-words leading-snug">
                            {activePanelNode.label}
                          </CardTitle>
                          <p className="text-xs text-muted-foreground break-words">
                            {activePanelNode.subtitle}
                          </p>
                        </div>
                      ) : (
                        <div className="min-w-0 space-y-1">
                          <div className="flex items-center gap-2">
                            <EntityShapeGlyph type="commit" color="var(--theme-indigo)" size={16} grouped />
                            <span
                              className="text-xs font-semibold uppercase tracking-wider"
                              style={{ color: "var(--theme-indigo)" }}
                            >
                              Grouped commits
                            </span>
                          </div>
                          <CardTitle className="text-base">
                            {panelTarget.kind === "commit-cluster"
                              ? `${panelTarget.commitIds.length} commits`
                              : "Commits"}
                          </CardTitle>
                          {panelTarget.kind === "commit-cluster" && (
                            <p className="text-xs text-muted-foreground">
                              {panelTarget.relationLabel} · from {panelTarget.parentLabel}
                            </p>
                          )}
                        </div>
                      )}

                      <button
                        type="button"
                        onClick={() => setPanelTarget(null)}
                        aria-label="Close details panel"
                        className="rounded-lg p-1.5 text-muted-foreground hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring shrink-0"
                      >
                        <X className="h-4 w-4" aria-hidden="true" />
                      </button>
                    </CardHeader>

                    <CardContent className="space-y-4">
                      {panelTarget.kind === "node" && activePanelNode ? (
                        <>
                          {/* Metadata */}
                          <div className="rounded-xl bg-secondary/45 p-3 text-xs space-y-1.5">
                            {activePanelNode.date && (
                              <div>
                                <span className="text-muted-foreground">Date: </span>
                                <span className="font-medium text-foreground">{activePanelNode.date}</span>
                              </div>
                            )}
                            {activePanelNode.type === "theme" &&
                              typeof activePanelNode.meta.summary === "string" && (
                                <p className="text-foreground leading-relaxed">
                                  {activePanelNode.meta.summary}
                                </p>
                              )}
                            {activePanelNode.type === "person" &&
                              Array.isArray(activePanelNode.meta.aliases) &&
                              activePanelNode.meta.aliases.length > 0 && (
                                <div>
                                  <span className="text-muted-foreground">Merged aliases: </span>
                                  <span className="text-foreground">
                                    {(activePanelNode.meta.aliases as string[]).join(", ")}
                                  </span>
                                </div>
                              )}
                            {activePanelNode.type === "commit" && (
                              <div>
                                <span className="text-muted-foreground">Theme: </span>
                                <span className="font-medium text-foreground">
                                  {String(activePanelNode.meta.theme_label ?? "Other")}
                                </span>
                                {" · "}
                                <span className="text-muted-foreground">
                                  {Number(activePanelNode.meta.changed_files_count ?? 0)} files changed
                                </span>
                              </div>
                            )}
                          </div>

                          {/* Actions: Focus Here, Expand, GitHub Link */}
                          <div className="flex flex-wrap gap-2">
                            {activePanelNode.id !== focusNode.id && (
                              <Button
                                size="sm"
                                onClick={() => selectFocusNode(activePanelNode.id)}
                              >
                                <Focus className="h-3.5 w-3.5 mr-1.5" aria-hidden="true" />
                                Focus graph here
                              </Button>
                            )}
                            {activePanelNode.url && (
                              <Button size="sm" variant="outline" asChild>
                                <a
                                  href={activePanelNode.url}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                >
                                  <span>Open on GitHub</span>
                                  <ExternalLink className="h-3.5 w-3.5 ml-1.5" aria-hidden="true" />
                                </a>
                              </Button>
                            )}
                          </div>

                          {/* Direct Connections List */}
                          <div className="space-y-2 pt-2 border-t border-border/60">
                            <div className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                              Direct connections ({panelDirectConnections.length})
                            </div>
                            <div className="max-h-72 overflow-y-auto space-y-1.5 pr-1">
                              {panelDirectConnections.slice(0, 20).map((rel, i) => {
                                const rTokens = getNodeVisualTokens(rel.node);
                                return (
                                  <button
                                    key={`${rel.edge.id}-${i}`}
                                    type="button"
                                    onClick={() => selectFocusNode(rel.node.id)}
                                    className="w-full flex items-center justify-between gap-2 rounded-lg border border-border/70 bg-background/60 px-2.5 py-2 text-left text-xs hover:border-primary/40 hover:bg-primary/5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                                  >
                                    <div className="flex min-w-0 items-center gap-2">
                                      <EntityShapeGlyph
                                        type={rel.node.type}
                                        color={rTokens.colorVar}
                                        size={14}
                                      />
                                      <div className="min-w-0">
                                        <div className="text-[10px] font-medium uppercase tracking-wide text-muted-foreground">
                                          {rel.relationLabel} · {NODE_TYPE_META[rel.node.type].singular}
                                        </div>
                                        <div className="truncate font-medium text-foreground">
                                          {rel.node.label}
                                        </div>
                                      </div>
                                    </div>
                                    <ChevronRight className="h-3.5 w-3.5 text-muted-foreground shrink-0" aria-hidden="true" />
                                  </button>
                                );
                              })}
                              {panelDirectConnections.length > 20 && (
                                <p className="text-[11px] text-muted-foreground px-1">
                                  Showing first 20 of {panelDirectConnections.length} connections. Expand on canvas to inspect subsets.
                                </p>
                              )}
                            </div>
                          </div>
                        </>
                      ) : panelTarget.kind === "commit-cluster" ? (
                        <>
                          <div className="flex flex-wrap gap-2">
                            <Button
                              size="sm"
                              onClick={() => toggleExpandCommits(panelTarget.clusterKey)}
                            >
                              <Layers className="h-3.5 w-3.5 mr-1.5" aria-hidden="true" />
                              {expandedCommitClusters.has(panelTarget.clusterKey)
                                ? "Collapse commits on graph"
                                : "Expand commits on graph"}
                            </Button>
                          </div>

                          <div className="max-h-80 overflow-y-auto space-y-2 pt-2 border-t border-border/60 pr-1">
                            {panelTarget.commitIds.map((cid) => {
                              const cNode = nodeMap.get(cid);
                              if (!cNode) return null;
                              return (
                                <div
                                  key={cid}
                                  className="rounded-lg border border-border/70 bg-background/70 p-2.5 text-xs space-y-1.5"
                                >
                                  <div className="flex items-start justify-between gap-2">
                                    <button
                                      type="button"
                                      onClick={() => selectFocusNode(cNode.id)}
                                      className="font-medium text-foreground text-left hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring rounded"
                                    >
                                      {cNode.label}
                                    </button>
                                    {cNode.url && (
                                      <a
                                        href={cNode.url}
                                        target="_blank"
                                        rel="noopener noreferrer"
                                        aria-label={`Open commit ${String(cNode.meta.short_sha ?? "")} on GitHub`}
                                        className="shrink-0 text-primary hover:underline inline-flex items-center gap-1 font-mono text-[11px]"
                                      >
                                        <span>{String(cNode.meta.short_sha ?? "")}</span>
                                        <ExternalLink className="h-3 w-3" aria-hidden="true" />
                                      </a>
                                    )}
                                  </div>
                                  <div className="text-[11px] text-muted-foreground">
                                    {cNode.subtitle}
                                    {cNode.date ? ` · ${cNode.date}` : ""}
                                  </div>
                                </div>
                              );
                            })}
                          </div>
                        </>
                      ) : null}
                    </CardContent>
                  </Card>
                </motion.aside>
              )}
            </AnimatePresence>
          </div>
        </div>
      )}
    </div>
  );
}

function ListTreeConnections({
  parentId,
  adjacency,
  visited,
  expandedNodeIds,
  expandedCommitClusters,
  visibleLimits,
  onInspectNode,
  onInspectCluster,
  onToggleExpandNode,
  onToggleExpandCommits,
  onShowMore,
  nodeMap,
  depth,
}: {
  parentId: string;
  adjacency: Map<string, TreeNeighbor[]>;
  visited: Set<string>;
  expandedNodeIds: Set<string>;
  expandedCommitClusters: Set<string>;
  visibleLimits: Record<string, number>;
  onInspectNode: (nodeId: string) => void;
  onInspectCluster: (
    clusterKey: string,
    parentLabel: string,
    relationLabel: string,
    commitIds: string[]
  ) => void;
  onToggleExpandNode: (nodeId: string) => void;
  onToggleExpandCommits: (clusterKey: string) => void;
  onShowMore: (limitKey: string) => void;
  nodeMap: Map<string, ExplorerNode>;
  depth: number;
}) {
  const allNeighbors = (adjacency.get(parentId) ?? []).filter((n) => !visited.has(n.node.id));
  if (allNeighbors.length === 0) {
    return depth === 0 ? (
      <p className="text-sm text-muted-foreground">
        No direct connections match the active filters.
      </p>
    ) : null;
  }

  const nonCommits = allNeighbors.filter((n) => n.node.type !== "commit");
  const commits = allNeighbors.filter((n) => n.node.type === "commit");
  const parentLabel = nodeMap.get(parentId)?.label ?? "Selection";

  const limitKey = `neighbors:${parentId}`;
  const extraLimit = visibleLimits[limitKey] ?? 0;
  const { visible: visibleNonCommits, hiddenCount: hiddenNonCommitCount } =
    allocateDirectNeighbors(nonCommits, extraLimit);

  const clusterKey = `commits:${parentId}`;
  const commitsExpanded = expandedCommitClusters.has(clusterKey);
  const cLimit = DEFAULT_COMMIT_EXPAND_LIMIT + (visibleLimits[clusterKey] ?? 0);
  const visibleCommits = commitsExpanded ? commits.slice(0, cLimit) : [];

  const nextVisited = new Set(visited);
  for (const n of visibleNonCommits) nextVisited.add(n.node.id);
  for (const c of commits) nextVisited.add(c.node.id);

  return (
    <ul className={cn("space-y-2", depth > 0 && "ml-4 pl-3 border-l border-border/70 mt-2")}>
      {commits.length >= 2 && !commitsExpanded && (
        <li className="rounded-xl border border-border/80 bg-background/60 p-3 flex flex-wrap items-center justify-between gap-2">
          <button
            type="button"
            onClick={() =>
              onInspectCluster(
                clusterKey,
                parentLabel,
                commits[0].relationLabel,
                commits.map((c) => c.node.id)
              )
            }
            className="flex items-center gap-2.5 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring rounded"
          >
            <EntityShapeGlyph type="commit" color="var(--theme-indigo)" size={18} grouped />
            <div>
              <span className="text-sm font-medium text-foreground">{commits.length} commits</span>
              <span className="ml-2 text-xs text-muted-foreground">({commits[0].relationLabel})</span>
            </div>
          </button>
          <Button size="sm" variant="outline" onClick={() => onToggleExpandCommits(clusterKey)}>
            Expand
          </Button>
        </li>
      )}

      {commitsExpanded && commits.length >= 2 && (
        <li className="flex flex-wrap items-center gap-2">
          <Button size="sm" variant="ghost" onClick={() => onToggleExpandCommits(clusterKey)}>
            Collapse {commits.length} commits
          </Button>
          {commits.length > visibleCommits.length && (
            <Button size="sm" variant="outline" onClick={() => onShowMore(clusterKey)}>
              Show more (+{commits.length - visibleCommits.length} commits)
            </Button>
          )}
        </li>
      )}

      {(commits.length === 1 ? commits : visibleCommits).map((c) => {
        const isExpanded = expandedNodeIds.has(c.node.id);
        const childCount = (adjacency.get(c.node.id) ?? []).filter(
          (n) => !nextVisited.has(n.node.id)
        ).length;
        return (
          <li key={c.node.id} className="rounded-xl border border-border/80 bg-background/60 p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <button
                type="button"
                onClick={() => onInspectNode(c.node.id)}
                className="flex min-w-0 flex-1 items-center gap-2.5 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring rounded"
              >
                <EntityShapeGlyph type="commit" color="var(--theme-indigo)" size={17} />
                <div className="min-w-0">
                  <div className="text-[11px] font-medium text-muted-foreground">
                    {c.relationLabel} · Commit
                  </div>
                  <div className="truncate text-sm font-medium text-foreground">{c.node.label}</div>
                </div>
              </button>
              {childCount > 0 && (
                <Button
                  size="sm"
                  variant="outline"
                  aria-expanded={isExpanded}
                  onClick={() => onToggleExpandNode(c.node.id)}
                >
                  {isExpanded ? "Collapse" : `Expand (+${childCount})`}
                </Button>
              )}
            </div>
            {isExpanded && (
              <ListTreeConnections
                parentId={c.node.id}
                adjacency={adjacency}
                visited={nextVisited}
                expandedNodeIds={expandedNodeIds}
                expandedCommitClusters={expandedCommitClusters}
                visibleLimits={visibleLimits}
                onInspectNode={onInspectNode}
                onInspectCluster={onInspectCluster}
                onToggleExpandNode={onToggleExpandNode}
                onToggleExpandCommits={onToggleExpandCommits}
                onShowMore={onShowMore}
                nodeMap={nodeMap}
                depth={depth + 1}
              />
            )}
          </li>
        );
      })}

      {visibleNonCommits.map((item) => {
        const tokens = getNodeVisualTokens(item.node);
        const isExpanded = expandedNodeIds.has(item.node.id);
        const childCount = (adjacency.get(item.node.id) ?? []).filter(
          (n) => !nextVisited.has(n.node.id)
        ).length;
        return (
          <li key={item.node.id} className="rounded-xl border border-border/80 bg-background/60 p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <button
                type="button"
                onClick={() => onInspectNode(item.node.id)}
                className="flex min-w-0 flex-1 items-center gap-2.5 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring rounded"
              >
                <EntityShapeGlyph type={item.node.type} color={tokens.colorVar} size={17} />
                <div className="min-w-0">
                  <div className="text-[11px] font-medium text-muted-foreground">
                    {item.relationLabel} · {NODE_TYPE_META[item.node.type].singular}
                  </div>
                  <div className="truncate text-sm font-medium text-foreground">
                    {item.node.label}
                  </div>
                </div>
              </button>
              {childCount > 0 && (
                <Button
                  size="sm"
                  variant="outline"
                  aria-expanded={isExpanded}
                  onClick={() => onToggleExpandNode(item.node.id)}
                >
                  {isExpanded ? "Collapse" : `Expand (+${childCount})`}
                </Button>
              )}
            </div>
            {isExpanded && (
              <ListTreeConnections
                parentId={item.node.id}
                adjacency={adjacency}
                visited={nextVisited}
                expandedNodeIds={expandedNodeIds}
                expandedCommitClusters={expandedCommitClusters}
                visibleLimits={visibleLimits}
                onInspectNode={onInspectNode}
                onInspectCluster={onInspectCluster}
                onToggleExpandNode={onToggleExpandNode}
                onToggleExpandCommits={onToggleExpandCommits}
                onShowMore={onShowMore}
                nodeMap={nodeMap}
                depth={depth + 1}
              />
            )}
          </li>
        );
      })}

      {hiddenNonCommitCount > 0 && (
        <li>
          <Button size="sm" variant="outline" onClick={() => onShowMore(limitKey)}>
            Show more (+{hiddenNonCommitCount} hidden)
          </Button>
        </li>
      )}
    </ul>
  );
}
