"use client";

import { use, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import axios from "axios";
import {
  AnimatePresence,
  animate,
  motion,
  useMotionValue,
  useReducedMotion,
} from "framer-motion";
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  BarChart3,
  CalendarClock,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  CircleDot,
  Clock,
  Compass,
  ExternalLink,
  FileCode2,
  Filter,
  GitBranch,
  GitCommit,
  GitPullRequest,
  HelpCircle,
  LayoutGrid,
  Lightbulb,
  MessageSquareCode,
  Network,
  PauseCircle,
  RefreshCw,
  Search,
  ShieldCheck,
  Sparkles,
  UserRound,
  Users,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip as RechartsTooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import {
  graphApi,
  type GraphNode,
  type PersonProfile,
  type ProjectGraph,
  type ProjectHealthResponse,
  type ProjectInsightsOverview,
  type ProjectNextStepsResponse,
  type ProjectPeopleResponse,
  type ProjectTimelineResponse,
  type ProjectVerificationReport,
  type TimelineItem,
  type TimelinePeriodItem,
} from "@/lib/graph-api";
import { GraphExplorerView } from "@/components/graph/graph-explorer-view";
import {
  filterTimelineItemsBySelection,
  getIdentityInvalidationKeys,
} from "@/lib/insight-filters";
import { projectsApi } from "@/lib/projects-api";
import { useAuthStore } from "@/lib/store";
import { getThemeAccent } from "@/lib/theme-palette";
import { cn, formatRelativeTime } from "@/lib/utils";

interface Props {
  params: Promise<{ workspace: string }>;
  searchParams: Promise<{ project?: string; tab?: string }>;
}

type InsightTab = "overview" | "timeline" | "people" | "health" | "next" | "graph";

const INSIGHT_TABS: {
  id: InsightTab;
  label: string;
  icon: typeof BarChart3;
  ready: boolean;
}[] = [
  { id: "overview", label: "Overview", icon: BarChart3, ready: true },
  { id: "timeline", label: "Timeline", icon: CalendarClock, ready: true },
  { id: "people", label: "People", icon: Users, ready: true },
  { id: "health", label: "GitHub Health", icon: ShieldCheck, ready: true },
  { id: "next", label: "Next Steps", icon: Lightbulb, ready: true },
  { id: "graph", label: "Graph", icon: Network, ready: true },
];

export default function GraphPage({ params, searchParams }: Props) {
  const { workspace } = use(params);
  const { project: requestedProjectId, tab: requestedTab } = use(searchParams);
  const queryClient = useQueryClient();
  const storeProjectId = useAuthStore((s) => s.selectedProjectId);
  const setStoreProjectId = useAuthStore((s) => s.setSelectedProjectId);
  const [activeTab, setActiveTab] = useState<InsightTab>(() =>
    INSIGHT_TABS.some((t) => t.id === requestedTab)
      ? (requestedTab as InsightTab)
      : "overview"
  );

  useEffect(() => {
    if (requestedTab && INSIGHT_TABS.some((t) => t.id === requestedTab)) {
      setActiveTab(requestedTab as InsightTab);
    }
  }, [requestedTab]);

  const {
    data: projects = [],
    isLoading: projectsLoading,
    error: projectsError,
  } = useQuery({
    queryKey: ["projects", workspace],
    queryFn: () => projectsApi.list(workspace),
  });

  const selectedProjectId = useMemo(() => {
    if (storeProjectId && projects.some((p) => p.id === storeProjectId)) {
      return storeProjectId;
    }
    if (requestedProjectId) {
      if (projects.length === 0 || projects.some((p) => p.id === requestedProjectId)) {
        return requestedProjectId;
      }
    }
    const syncedProject = projects.find((p) => p.synced_at !== null);
    return syncedProject?.id ?? projects[0]?.id ?? "";
  }, [requestedProjectId, storeProjectId, projects]);

  useEffect(() => {
    if (selectedProjectId && selectedProjectId !== storeProjectId) {
      setStoreProjectId(selectedProjectId);
    }
  }, [selectedProjectId, storeProjectId, setStoreProjectId]);

  const {
    data: projectOverview = null,
    isLoading: overviewLoading,
    isFetching: overviewFetching,
    error: overviewError,
    refetch: refetchOverview,
  } = useQuery({
    queryKey: ["graph-overview", workspace, selectedProjectId],
    queryFn: () => graphApi.getProjectOverview(workspace, selectedProjectId),
    enabled: !!selectedProjectId,
  });

  const {
    data: projectTimeline = null,
    isLoading: timelineLoading,
    isFetching: timelineFetching,
    error: timelineError,
    refetch: refetchTimeline,
  } = useQuery({
    queryKey: ["graph-timeline", workspace, selectedProjectId],
    queryFn: () => graphApi.getProjectTimeline(workspace, selectedProjectId),
    enabled: !!selectedProjectId && activeTab === "timeline",
  });

  const {
    data: projectPeople = null,
    isLoading: peopleLoading,
    isFetching: peopleFetching,
    error: peopleError,
    refetch: refetchPeople,
  } = useQuery({
    queryKey: ["graph-people", workspace, selectedProjectId],
    queryFn: () => graphApi.getProjectPeople(workspace, selectedProjectId),
    enabled: !!selectedProjectId && activeTab === "people",
  });

  const {
    data: projectHealth = null,
    isLoading: healthLoading,
    isFetching: healthFetching,
    error: healthError,
    refetch: refetchHealth,
  } = useQuery({
    queryKey: ["graph-health", workspace, selectedProjectId],
    queryFn: () => graphApi.getProjectHealth(workspace, selectedProjectId),
    enabled: !!selectedProjectId && activeTab === "health",
  });

  const {
    data: projectNextSteps = null,
    isLoading: nextStepsLoading,
    isFetching: nextStepsFetching,
    error: nextStepsError,
    refetch: refetchNextSteps,
  } = useQuery({
    queryKey: ["graph-next-steps", workspace, selectedProjectId],
    queryFn: () => graphApi.getProjectNextSteps(workspace, selectedProjectId),
    enabled: !!selectedProjectId && activeTab === "next",
  });

  const {
    data: projectExplorer = null,
    isLoading: explorerLoading,
    isFetching: explorerFetching,
    error: explorerError,
    refetch: refetchExplorer,
  } = useQuery({
    queryKey: ["graph-explorer", workspace, selectedProjectId],
    queryFn: () => graphApi.getProjectExplorer(workspace, selectedProjectId),
    enabled: !!selectedProjectId && activeTab === "graph",
  });

  const error = useMemo(() => {
    if (projectsError) return "Could not load projects for this workspace.";
    if (activeTab === "overview" && overviewError) {
      return "Could not load this project's overview.";
    }
    if (activeTab === "timeline" && timelineError) {
      return "Could not load this project's timeline.";
    }
    if (activeTab === "people" && peopleError) {
      return "Could not load contributor insights for this project.";
    }
    if (activeTab === "health" && healthError) {
      return "Could not run GitHub health checks for this project.";
    }
    if (activeTab === "next" && nextStepsError) {
      return "Could not compute next-step suggestions for this project.";
    }
    if (activeTab === "graph" && explorerError) {
      const detail = axios.isAxiosError<{ detail?: string }>(explorerError)
        ? explorerError.response?.data?.detail
        : undefined;
      return detail ?? "Could not load this project's connection graph.";
    }
    return null;
  }, [projectsError, overviewError, timelineError, peopleError, healthError, nextStepsError, explorerError, activeTab]);

  const selectedProject = projects.find((project) => project.id === selectedProjectId);
  const isRefreshing =
    overviewFetching ||
    timelineFetching ||
    peopleFetching ||
    healthFetching ||
    nextStepsFetching ||
    explorerFetching;
  const prefersReducedMotion = useReducedMotion();
  const tabButtonRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const [verifyReport, setVerifyReport] = useState<ProjectVerificationReport | null>(null);
  const [verifyLoading, setVerifyLoading] = useState(false);
  const [verifyError, setVerifyError] = useState<string | null>(null);

  useEffect(() => {
    setVerifyReport(null);
    setVerifyError(null);
  }, [selectedProjectId]);

  const handleRunVerification = async () => {
    if (!selectedProjectId) return;
    setVerifyLoading(true);
    setVerifyError(null);
    try {
      const report = await graphApi.verifyProject(workspace, selectedProjectId);
      setVerifyReport(report);
    } catch {
      setVerifyError("Could not run accuracy audit for this project.");
    } finally {
      setVerifyLoading(false);
    }
  };

  const handleRefresh = () => {
    void refetchOverview();
    if (activeTab === "timeline") {
      void refetchTimeline();
    }
    if (activeTab === "people") {
      void refetchPeople();
    }
    if (activeTab === "health") {
      void refetchHealth();
    }
    if (activeTab === "next") {
      void refetchNextSteps();
    }
    if (activeTab === "graph") {
      void refetchExplorer();
    }
  };

  const handleRetryActiveView = () => {
    if (projectsError) {
      void queryClient.invalidateQueries({ queryKey: ["projects", workspace] });
      return;
    }
    if (activeTab === "overview") void refetchOverview();
    else if (activeTab === "timeline") void refetchTimeline();
    else if (activeTab === "people") void refetchPeople();
    else if (activeTab === "health") void refetchHealth();
    else if (activeTab === "next") void refetchNextSteps();
    else if (activeTab === "graph") void refetchExplorer();
  };

  const handleTabKeyDown = (event: React.KeyboardEvent<HTMLButtonElement>, index: number) => {
    let nextIndex = index;
    if (event.key === "ArrowRight") {
      nextIndex = (index + 1) % INSIGHT_TABS.length;
    } else if (event.key === "ArrowLeft") {
      nextIndex = (index - 1 + INSIGHT_TABS.length) % INSIGHT_TABS.length;
    } else if (event.key === "Home") {
      nextIndex = 0;
    } else if (event.key === "End") {
      nextIndex = INSIGHT_TABS.length - 1;
    } else {
      return;
    }
    event.preventDefault();
    setActiveTab(INSIGHT_TABS[nextIndex].id);
    tabButtonRefs.current[nextIndex]?.focus();
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-xs text-muted-foreground max-w-2xl">
          Track recent progress, contributor ownership, repository health, suggested next steps, and interactive connections.
        </p>

        <div className="flex items-center gap-2">
          <label htmlFor="graph-project" className="text-xs font-medium text-muted-foreground">
            Project
          </label>
          <select
            id="graph-project"
            value={selectedProjectId}
            onChange={(event) => {
              const val = event.target.value;
              setStoreProjectId(val || null);
            }}
            disabled={projectsLoading || projects.length === 0}
            className="h-8 min-w-44 sm:min-w-52 rounded-xl border border-border/80 bg-card px-2.5 text-xs font-medium text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            {projects.length === 0 && <option value="">No projects</option>}
            {projects.map((project) => (
              <option key={project.id} value={project.id}>
                {project.name}
              </option>
            ))}
          </select>
          <Button
            variant="outline"
            size="icon"
            aria-label="Refresh project data"
            title="Refresh project data"
            disabled={!selectedProjectId || isRefreshing}
            onClick={handleRefresh}
            className="h-8 w-8 rounded-xl"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${isRefreshing ? "animate-spin" : ""}`} />
          </Button>
          {selectedProjectId && (
            <>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={handleRunVerification}
                disabled={verifyLoading}
                className="h-8 gap-1.5 rounded-xl text-xs"
                title="Verify Graph counts and Copilot accuracy against raw repository data"
              >
                <ShieldCheck className="h-3.5 w-3.5 text-[#166534]" />
                <span>{verifyLoading ? "Verifying..." : "Verify Accuracy"}</span>
              </Button>
              <Button asChild size="sm" variant="outline" className="h-8 gap-1.5 rounded-xl text-xs">
                <Link href={`/${workspace}/copilot?project=${selectedProjectId}`}>
                  <MessageSquareCode className="h-3.5 w-3.5 text-primary" />
                  <span>Ask Copilot</span>
                </Link>
              </Button>
            </>
          )}
        </div>
      </div>

      {projects.length > 0 && (
        <div
          role="tablist"
          aria-label="Project intelligence views"
          className="inline-flex max-w-full flex-wrap items-center gap-1 rounded-2xl border border-border/70 bg-secondary/60 p-1"
        >
          {INSIGHT_TABS.map((tab, idx) => {
            const Icon = tab.icon;
            const active = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                ref={(el) => {
                  tabButtonRefs.current[idx] = el;
                }}
                type="button"
                role="tab"
                id={`insight-tab-${tab.id}`}
                aria-selected={active}
                tabIndex={active ? 0 : -1}
                onKeyDown={(e) => handleTabKeyDown(e, idx)}
                onClick={() => setActiveTab(tab.id)}
                className={cn(
                  "relative inline-flex min-h-[34px] items-center gap-1.5 rounded-xl px-3.5 py-1.5 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                  active
                    ? "text-foreground"
                    : "text-muted-foreground hover:text-foreground"
                )}
              >
                {active && (
                  <motion.span
                    layoutId="graph-active-tab-pill"
                    transition={
                      prefersReducedMotion
                        ? { duration: 0 }
                        : { type: "spring", stiffness: 460, damping: 36 }
                    }
                    className="absolute inset-0 rounded-xl border border-border/70 bg-card shadow-sm"
                    aria-hidden="true"
                  />
                )}
                <Icon
                  className={cn("relative z-10 h-3.5 w-3.5", active && "text-primary")}
                  aria-hidden="true"
                />
                <span className="relative z-10">{tab.label}</span>
                {!tab.ready && (
                  <span className="relative z-10 rounded-full bg-secondary px-1.5 py-0.2 font-mono text-[9px] uppercase text-muted-foreground">
                    Soon
                  </span>
                )}
              </button>
            );
          })}
        </div>
      )}

      {error && (
        <Alert variant="error" className="flex flex-wrap items-center justify-between gap-3">
          <span>{error}</span>
          <Button size="sm" variant="outline" onClick={handleRetryActiveView}>
            Retry
          </Button>
        </Alert>
      )}

      {verifyError && <Alert variant="error">{verifyError}</Alert>}

      {verifyReport && (
        <Card className="border-border/80 bg-card/95">
          <CardHeader className="pb-2 flex flex-row flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <ShieldCheck
                className={cn(
                  "h-4 w-4",
                  verifyReport.overall_status === "verified" ? "text-[#166534]" : "text-[#b4690e]"
                )}
              />
              <CardTitle className="text-sm font-semibold">
                Ground-Truth Audit · {verifyReport.project_name}
              </CardTitle>
              <span
                className={cn(
                  "rounded-full px-2 py-0.5 text-[10px] font-semibold",
                  verifyReport.overall_status === "verified"
                    ? "bg-[#166534]/15 text-[#166534]"
                    : "bg-[#b4690e]/15 text-[#b4690e]"
                )}
              >
                {verifyReport.summary.oracle_passed}/{verifyReport.summary.oracle_total} Oracles ({verifyReport.summary.accuracy_pct}%) · Parity {verifyReport.summary.parity_passed}/{verifyReport.summary.parity_total} · Hallucinations {verifyReport.summary.hallucination_rate}
                {verifyReport.summary.duration_ms != null ? ` · ${verifyReport.summary.duration_ms} ms` : ""}
              </span>
            </div>
            <Button
              variant="ghost"
              size="sm"
              className="h-7 text-xs"
              onClick={() => setVerifyReport(null)}
            >
              Close
            </Button>
          </CardHeader>
          <CardContent className="grid grid-cols-1 lg:grid-cols-2 gap-3 pt-1">
            <div className="space-y-1.5">
              <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                Cross-Layer Parity (Postgres ↔ Copilot ↔ Explorer ↔ Neo4j)
              </p>
              {verifyReport.parity_checks.map((pc) => (
                <div
                  key={pc.check}
                  className="flex items-start justify-between gap-2 rounded-lg border border-border/60 bg-secondary/25 px-2.5 py-1.5 text-xs"
                >
                  <div>
                    <div className="font-medium text-foreground">{pc.check}</div>
                    <div className="text-[11px] text-muted-foreground">{pc.detail}</div>
                  </div>
                  <span
                    className={cn(
                      "shrink-0 rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase",
                      pc.status === "pass"
                        ? "bg-[#166534]/15 text-[#166534]"
                        : pc.status === "skipped"
                        ? "bg-secondary text-muted-foreground"
                        : "bg-destructive/15 text-destructive"
                    )}
                  >
                    {pc.status}
                  </span>
                </div>
              ))}
            </div>
            <div className="space-y-1.5">
              <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                Independent Oracle & Zero-Hallucination Benchmarks
              </p>
              {verifyReport.oracle_qa_checks.map((oc) => (
                <div
                  key={oc.category}
                  className="flex items-start justify-between gap-2 rounded-lg border border-border/60 bg-secondary/25 px-2.5 py-1.5 text-xs"
                >
                  <div className="min-w-0">
                    <div className="font-medium text-foreground truncate">
                      {oc.category} · <span className="font-normal text-muted-foreground">{oc.expected}</span>
                    </div>
                    <div className="text-[11px] text-muted-foreground truncate">
                      {oc.actual_badge ?? "Answer"}: {oc.actual_summary}
                    </div>
                  </div>
                  <span
                    className={cn(
                      "shrink-0 rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase",
                      oc.status === "pass"
                        ? "bg-[#166534]/15 text-[#166534]"
                        : "bg-destructive/15 text-destructive"
                    )}
                  >
                    {oc.status}
                  </span>
                </div>
              ))}
            </div>
          </CardContent>
        </Card>
      )}

      {projectsLoading && projects.length === 0 ? (
        <OverviewSkeleton />
      ) : projects.length === 0 ? (
        <Card className="border-dashed">
          <CardContent className="flex flex-col items-center py-20 text-center">
            <Network className="mb-4 h-8 w-8 text-primary" />
            <h3 className="font-semibold text-foreground">No projects in this workspace</h3>
            <p className="mt-2 max-w-sm text-sm text-muted-foreground">
              Create a project, link a GitHub repository, sync its data, and explore it here.
            </p>
            <Button asChild className="mt-5">
              <Link href={`/${workspace}/projects`}>Go to Projects</Link>
            </Button>
          </CardContent>
        </Card>
      ) : (
        <AnimatePresence mode="wait" initial={false}>
          <motion.div
            key={`${activeTab}-${selectedProjectId}`}
            role="tabpanel"
            aria-labelledby={`insight-tab-${activeTab}`}
            initial={prefersReducedMotion ? false : { opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={prefersReducedMotion ? undefined : { opacity: 0, y: -4 }}
            transition={prefersReducedMotion ? { duration: 0 } : { duration: 0.16, ease: "easeOut" }}
          >
            {activeTab === "overview" ? (
              overviewLoading && !projectOverview ? (
                <OverviewSkeleton />
              ) : projectOverview ? (
                <ProjectOverviewView
                  workspace={workspace}
                  overview={projectOverview}
                  hasGraph={Boolean(selectedProject?.synced_at)}
                  onOpenTimeline={() => setActiveTab("timeline")}
                  onOpenPeople={() => setActiveTab("people")}
                  onOpenGraph={() => setActiveTab("graph")}
                />
              ) : null
            ) : activeTab === "timeline" ? (
              timelineLoading && !projectTimeline ? (
                <OverviewSkeleton />
              ) : projectTimeline ? (
                <ProjectTimelineView
                  workspace={workspace}
                  timeline={projectTimeline}
                />
              ) : null
            ) : activeTab === "people" ? (
              peopleLoading && !projectPeople ? (
                <OverviewSkeleton />
              ) : projectPeople ? (
                <ProjectPeopleView
                  workspace={workspace}
                  people={projectPeople}
                />
              ) : null
            ) : activeTab === "health" ? (
              healthLoading && !projectHealth ? (
                <OverviewSkeleton />
              ) : projectHealth ? (
                <ProjectHealthView health={projectHealth} />
              ) : null
            ) : activeTab === "next" ? (
              nextStepsLoading && !projectNextSteps ? (
                <OverviewSkeleton />
              ) : projectNextSteps ? (
                <ProjectNextStepsView
                  workspace={workspace}
                  nextSteps={projectNextSteps}
                  onOpenTab={(tab) => setActiveTab(tab)}
                />
              ) : null
            ) : activeTab === "graph" ? (
              explorerLoading && !projectExplorer ? (
                <OverviewSkeleton />
              ) : projectExplorer && projectExplorer.nodes.length > 0 ? (
                <GraphExplorerView
                  key={projectExplorer.project_id}
                  explorer={projectExplorer}
                  onOpenPeople={() => setActiveTab("people")}
                  onOpenTimeline={() => setActiveTab("timeline")}
                  onFetchSubgraph={(opts) =>
                    graphApi.getProjectExplorer(workspace, selectedProjectId, opts)
                  }
                />
              ) : (
                <Card className="border-dashed">
                  <CardContent className="flex flex-col items-center py-20 text-center">
                    <GitPullRequest className="mb-4 h-8 w-8 text-primary" />
                    <h3 className="font-semibold">No repository connections to explore yet</h3>
                    <p className="mt-2 max-w-md text-sm text-muted-foreground">
                      Sync a GitHub repository on the Projects page to explore people, themes, pull requests, commits, issues, and files.
                    </p>
                    <Button asChild className="mt-5">
                      <Link href={`/${workspace}/projects`}>Go to Projects</Link>
                    </Button>
                  </CardContent>
                </Card>
              )
            ) : (
              <PlannedViewCard tab={activeTab} onBackToOverview={() => setActiveTab("overview")} />
            )}
          </motion.div>
        </AnimatePresence>
      )}
    </div>
  );
}

function TermHint({ term, explanation }: { term: string; explanation: string }) {
  return (
    <span className="group relative inline-flex items-center gap-1">
      <span>{term}</span>
      <span
        tabIndex={0}
        aria-label={explanation}
        title={explanation}
        className="inline-flex h-4 w-4 items-center justify-center rounded-full text-muted-foreground hover:text-foreground cursor-help focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <HelpCircle className="h-3.5 w-3.5" />
      </span>
      <span
        role="tooltip"
        className="pointer-events-none absolute left-0 top-full mt-1.5 z-50 w-56 rounded-lg border bg-popover p-2.5 text-[11px] font-normal normal-case tracking-normal text-popover-foreground shadow-md opacity-0 translate-y-1 transition-all duration-150 group-hover:opacity-100 group-hover:translate-y-0 group-focus-within:opacity-100 group-focus-within:translate-y-0"
      >
        {explanation}
      </span>
    </span>
  );
}

function plural(count: number, singular: string, pluralWord?: string) {
  return `${count} ${count === 1 ? singular : (pluralWord ?? `${singular}s`)}`;
}

function OverviewSkeleton() {
  return (
    <div className="space-y-6" aria-busy="true" aria-label="Loading project insights">
      <Card>
        <CardContent className="p-6 sm:p-7 space-y-3">
          <Skeleton className="h-4 w-36" />
          <Skeleton className="h-6 w-11/12" />
          <Skeleton className="h-6 w-2/3" />
        </CardContent>
      </Card>
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-4">
        {Array.from({ length: 5 }).map((_, idx) => (
          <Card key={idx}>
            <CardContent className="p-5 space-y-2.5">
              <Skeleton className="h-3.5 w-20" />
              <Skeleton className="h-8 w-16" />
              <Skeleton className="h-3 w-28" />
            </CardContent>
          </Card>
        ))}
      </div>
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        <Card className="lg:col-span-7">
          <CardContent className="p-6 space-y-4">
            <Skeleton className="h-4 w-40" />
            <Skeleton className="h-64 w-full" />
          </CardContent>
        </Card>
        <Card className="lg:col-span-5">
          <CardContent className="p-6 space-y-3">
            <Skeleton className="h-4 w-44" />
            <Skeleton className="h-12 w-full" />
            <Skeleton className="h-12 w-full" />
            <Skeleton className="h-12 w-full" />
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

function AnimatedCount({ value, resetKey }: { value: number; resetKey: string }) {
  const prefersReducedMotion = useReducedMotion();
  const motionValue = useMotionValue(0);
  const [display, setDisplay] = useState(prefersReducedMotion ? value : 0);

  useEffect(() => {
    if (prefersReducedMotion) {
      setDisplay(value);
      return;
    }
    motionValue.set(0);
    const controls = animate(motionValue, value, {
      duration: 0.36,
      ease: [0.22, 1, 0.36, 1],
      onUpdate: (latest) => setDisplay(Math.round(latest)),
    });
    return () => controls.stop();
  }, [value, resetKey, prefersReducedMotion, motionValue]);

  return <span className="tabular-nums">{display.toLocaleString()}</span>;
}

function ProjectOverviewView({
  workspace,
  overview,
  hasGraph,
  onOpenTimeline,
  onOpenPeople,
  onOpenGraph,
}: {
  workspace: string;
  overview: ProjectInsightsOverview;
  hasGraph: boolean;
  onOpenTimeline: () => void;
  onOpenPeople: () => void;
  onOpenGraph: () => void;
}) {
  const queryClient = useQueryClient();
  const prefersReducedMotion = useReducedMotion();
  const [resolvingId, setResolvingId] = useState<string | null>(null);
  const [identityError, setIdentityError] = useState<string | null>(null);
  const [showAllContributors, setShowAllContributors] = useState(false);
  const [showDataNotes, setShowDataNotes] = useState(false);

  useEffect(() => {
    setShowAllContributors(false);
    setShowDataNotes(false);
    setIdentityError(null);
  }, [overview.project_id]);

  const lastActivityLabel = overview.last_activity_at
    ? formatRelativeTime(overview.last_activity_at)
    : "No activity yet";
  const lastActivityDate = overview.last_activity_at
    ? new Date(overview.last_activity_at).toLocaleDateString(undefined, {
        month: "short",
        day: "numeric",
        year: "numeric",
      })
    : "Run Sync on Projects to pull activity";

  const handleResolveIdentity = async (
    sourceKey: string,
    targetKey: string,
    action: "confirm" | "dismiss"
  ) => {
    const pairId = `${sourceKey}::${targetKey}`;
    setResolvingId(pairId);
    setIdentityError(null);
    try {
      await graphApi.resolveIdentityMatch(workspace, overview.project_id, {
        source_key: sourceKey,
        target_key: targetKey,
        action,
      });
      const keys = getIdentityInvalidationKeys(workspace, overview.project_id);
      await Promise.all(
        keys.map((queryKey) => queryClient.invalidateQueries({ queryKey }))
      );
      await Promise.all(
        keys.map((queryKey) => queryClient.refetchQueries({ queryKey }))
      );
    } catch {
      setIdentityError("Could not save identity resolution. Please try again.");
    } finally {
      setResolvingId(null);
    }
  };

  const metrics: {
    term: string;
    explanation: string;
    numericValue?: number;
    textValue?: string;
    sub: string;
  }[] = [
    {
      term: "Total Commits",
      explanation:
        "All unique saved code snapshots recorded across the repository's history.",
      numericValue: overview.total_commits,
      sub: `${plural(overview.recent_commits_30d, "commit")} in last 30 days`,
    },
    {
      term: "Open PRs",
      explanation:
        "Pull Requests (PRs) are proposed code changes waiting to be reviewed or merged into the main codebase.",
      numericValue: overview.open_prs,
      sub:
        overview.closed_prs > 0
          ? `${plural(overview.closed_prs, "closed PR")} unmerged`
          : "Waiting for review",
    },
    {
      term: "Merged PRs",
      explanation:
        "Pull requests whose code changes were accepted and combined into the project's main codebase.",
      numericValue: overview.merged_prs,
      sub: "Accepted into main",
    },
    {
      term: "Active (30 Days)",
      explanation:
        "Contributors who committed code or opened/updated pull requests in the past 30 days.",
      numericValue: overview.active_contributors_30d.length,
      sub: `${plural(overview.all_time_contributors_count, "contributor")} all-time`,
    },
    {
      term: "Last Activity",
      explanation:
        "The most recent date someone saved code changes, updated a pull request, or logged an issue.",
      textValue: lastActivityLabel,
      sub: lastActivityDate,
    },
  ];

  const isMonthly = overview.commit_granularity === "month";
  const displayedContributors = showAllContributors
    ? overview.all_contributors
    : overview.active_contributors_30d;

  return (
    <div className="space-y-6">
      {/* 1. Narrative Hero — What's happening now */}
      <Card>
        <CardContent className="p-6 sm:p-7 flex flex-col lg:flex-row lg:items-center justify-between gap-6">
          <div className="space-y-2.5 max-w-3xl">
            <div className="flex flex-wrap items-center gap-2.5 text-xs">
              <span className="inline-flex items-center gap-1.5 font-semibold uppercase tracking-wider text-primary">
                <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
                <span>What&apos;s happening now</span>
              </span>
              {overview.github_repo && (
                <>
                  <span className="text-muted-foreground/50" aria-hidden="true">·</span>
                  <span className="font-mono text-muted-foreground">
                    {overview.github_repo}
                  </span>
                </>
              )}
            </div>

            <p className="text-base sm:text-lg font-medium text-foreground leading-relaxed">
              {overview.summary}
            </p>

            {overview.data_notes.length > 0 && (
              <div className="pt-0.5">
                <button
                  type="button"
                  aria-expanded={showDataNotes}
                  onClick={() => setShowDataNotes((v) => !v)}
                  className="inline-flex items-center gap-1 text-xs font-medium text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring rounded"
                >
                  {showDataNotes ? (
                    <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                  ) : (
                    <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  <span>Data notes ({overview.data_notes.length})</span>
                </button>
                <AnimatePresence initial={false}>
                  {showDataNotes && (
                    <motion.ul
                      initial={prefersReducedMotion ? false : { opacity: 0, height: 0 }}
                      animate={{ opacity: 1, height: "auto" }}
                      exit={prefersReducedMotion ? undefined : { opacity: 0, height: 0 }}
                      transition={prefersReducedMotion ? { duration: 0 } : { duration: 0.18 }}
                      className="overflow-hidden mt-2 space-y-1 pl-4 text-xs text-muted-foreground list-disc"
                    >
                      {overview.data_notes.map((note) => (
                        <li key={note}>{note}</li>
                      ))}
                    </motion.ul>
                  )}
                </AnimatePresence>
              </div>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2 shrink-0">
            <Button
              size="sm"
              variant="outline"
              onClick={onOpenTimeline}
              className="gap-1.5 rounded-xl"
            >
              <CalendarClock className="h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />
              <span>How it got here</span>
            </Button>
            <Button
              size="sm"
              variant="outline"
              onClick={onOpenGraph}
              className="gap-1.5 rounded-xl"
            >
              <Network className="h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />
              <span>{hasGraph ? "Graph" : "Graph Explorer"}</span>
            </Button>
            <Button asChild size="sm" className="gap-1.5 rounded-xl">
              <Link href={`/${workspace}/copilot?project=${overview.project_id}`}>
                <MessageSquareCode className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Ask AI</span>
              </Link>
            </Button>
          </div>
        </CardContent>
      </Card>

      {/* 2. Key Metrics Strip */}
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-4">
        {metrics.map((metric) => (
          <Card key={metric.term}>
            <CardContent className="p-5 space-y-2">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                <TermHint term={metric.term} explanation={metric.explanation} />
              </div>
              <div className="text-2xl sm:text-3xl font-semibold tracking-tight text-foreground">
                {metric.numericValue !== undefined ? (
                  <AnimatedCount value={metric.numericValue} resetKey={overview.project_id} />
                ) : (
                  metric.textValue
                )}
              </div>
              <p className="text-xs text-muted-foreground">{metric.sub}</p>
            </CardContent>
          </Card>
        ))}
      </div>

      {identityError && <Alert variant="error">{identityError}</Alert>}

      {/* Uncertain identity resolution prompt */}
      <AnimatePresence initial={false}>
        {overview.uncertain_identity_matches.length > 0 && (
          <motion.div
            initial={prefersReducedMotion ? false : { opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={prefersReducedMotion ? undefined : { opacity: 0, y: -4 }}
            transition={prefersReducedMotion ? { duration: 0 } : { duration: 0.2 }}
          >
            <Card className="border-[var(--theme-amber)]/35 bg-[var(--theme-amber-soft)]">
              <CardHeader className="pb-2">
                <CardTitle className="text-sm font-semibold text-foreground">
                  Possible Duplicate Contributor Identities
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-2.5">
                {overview.uncertain_identity_matches.map((match) => {
                  const pairId = `${match.source_key}::${match.target_key}`;
                  const busy = resolvingId === pairId;
                  return (
                    <div
                      key={pairId}
                      className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 rounded-xl border border-border/70 bg-card px-4 py-3"
                    >
                      <div className="min-w-0">
                        <div className="text-sm font-medium text-foreground">
                          Are <span className="font-semibold">{match.primary_name}</span>
                          {match.primary_login ? ` (@${match.primary_login})` : ""} and{" "}
                          <span className="font-semibold">{match.secondary_name}</span>
                          {match.secondary_login ? ` (@${match.secondary_login})` : ""} the same person?
                        </div>
                        <p className="text-xs text-muted-foreground mt-0.5">{match.reason}</p>
                      </div>
                      <div className="flex items-center gap-2 shrink-0">
                        <Button
                          size="sm"
                          disabled={busy}
                          onClick={() =>
                            void handleResolveIdentity(match.source_key, match.target_key, "confirm")
                          }
                        >
                          Confirm Merge
                        </Button>
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={busy}
                          onClick={() =>
                            void handleResolveIdentity(match.source_key, match.target_key, "dismiss")
                          }
                        >
                          Keep Separate
                        </Button>
                      </div>
                    </div>
                  );
                })}
              </CardContent>
            </Card>
          </motion.div>
        )}
      </AnimatePresence>

      {/* 3. Primary Focal Chart + Active People */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-stretch">
        <Card className="lg:col-span-7 flex flex-col">
          <CardHeader className="pb-2 flex flex-row items-center justify-between gap-2">
            <CardTitle className="text-sm font-semibold flex items-center gap-2">
              <TermHint
                term={isMonthly ? "Commits per Month" : "Commits per Week"}
                explanation="Commits are saved snapshots of code changes. Every period is shown in order — including quiet weeks or months with zero commits."
              />
            </CardTitle>
            <span className="text-xs text-muted-foreground font-mono">
              {plural(overview.total_commits, "commit")} total
            </span>
          </CardHeader>
          <CardContent className="flex-1 pt-3">
            {overview.commits_per_period.length === 0 ? (
              <div className="h-64 flex flex-col items-center justify-center rounded-xl border border-dashed text-center p-6">
                <p className="text-sm font-medium text-foreground">Not enough commit data yet</p>
                <p className="text-xs text-muted-foreground mt-1 max-w-sm">
                  Sync this project&apos;s repository on the Projects page to view progress over time.
                </p>
                <Button asChild variant="outline" size="sm" className="mt-4">
                  <Link href={`/${workspace}/projects`}>Go to Projects</Link>
                </Button>
              </div>
            ) : (
              <div className="h-72 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart
                    data={overview.commits_per_period}
                    margin={{ top: 8, right: 8, left: -18, bottom: 12 }}
                  >
                    <CartesianGrid
                      strokeDasharray="3 3"
                      stroke="hsl(var(--border))"
                      strokeOpacity={0.6}
                      vertical={false}
                    />
                    <XAxis
                      dataKey="label"
                      interval="preserveStartEnd"
                      minTickGap={26}
                      tick={{ fontSize: 11, fill: "hsl(var(--muted-foreground))" }}
                      axisLine={false}
                      tickLine={false}
                    />
                    <YAxis
                      allowDecimals={false}
                      tick={{ fontSize: 11, fill: "hsl(var(--muted-foreground))" }}
                      axisLine={false}
                      tickLine={false}
                    />
                    <RechartsTooltip
                      cursor={{ fill: "hsl(var(--secondary) / 0.6)" }}
                      contentStyle={{
                        backgroundColor: "hsl(var(--popover))",
                        borderColor: "hsl(var(--border))",
                        borderRadius: "0.75rem",
                        fontSize: "12px",
                        color: "hsl(var(--popover-foreground))",
                      }}
                      formatter={(value) => [
                        plural(Number(value ?? 0), "commit"),
                        "Saved changes",
                      ]}
                      labelFormatter={(_label, payload) =>
                        payload?.[0]?.payload?.full_label ?? String(_label)
                      }
                    />
                    <Bar
                      key={overview.project_id}
                      dataKey="commits"
                      fill="hsl(var(--primary))"
                      radius={[6, 6, 0, 0]}
                      maxBarSize={36}
                      isAnimationActive={!prefersReducedMotion}
                      animationBegin={0}
                      animationDuration={360}
                      animationEasing="ease-out"
                    />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            )}
          </CardContent>
        </Card>

        <Card className="lg:col-span-5 flex flex-col">
          <CardHeader className="pb-2 flex flex-row items-center justify-between gap-2">
            <CardTitle className="text-sm font-semibold flex items-center gap-2">
              <TermHint
                term={showAllContributors ? "All-Time Contributors" : "Active (Last 30 Days)"}
                explanation="Shows team members active in the last 30 days, with a switch to view everyone all-time. Listed alphabetically without ranking."
              />
            </CardTitle>
            {overview.all_time_contributors_count > 0 && (
              <button
                type="button"
                onClick={() => setShowAllContributors((v) => !v)}
                className="text-xs font-medium text-primary hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring rounded shrink-0"
              >
                {showAllContributors
                  ? `30-day active (${overview.active_contributors_30d.length})`
                  : `View all-time (${overview.all_time_contributors_count})`}
              </button>
            )}
          </CardHeader>
          <CardContent className="flex-1 pt-2 flex flex-col justify-between gap-3">
            {overview.all_time_contributors_count === 0 ? (
              <div className="h-56 flex items-center justify-center rounded-xl border border-dashed text-center p-6">
                <p className="text-xs text-muted-foreground">
                  No contributor activity recorded yet for this project.
                </p>
              </div>
            ) : displayedContributors.length === 0 ? (
              <div className="h-56 flex flex-col items-center justify-center rounded-xl border border-dashed text-center p-6 gap-2">
                <p className="text-sm font-medium text-foreground">
                  No contributors active in the last 30 days
                </p>
                <p className="text-xs text-muted-foreground">
                  {plural(overview.all_time_contributors_count, "contributor")} active in earlier periods.
                </p>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => setShowAllContributors(true)}
                >
                  Show all-time ({overview.all_time_contributors_count})
                </Button>
              </div>
            ) : (
              <ul className="divide-y divide-border/50 max-h-64 overflow-y-auto pr-1">
                {displayedContributors.map((person) => (
                  <li
                    key={person.id}
                    className="flex items-center justify-between gap-3 py-2.5 first:pt-1 last:pb-1"
                  >
                    <div className="flex items-center gap-3 min-w-0">
                      <span
                        aria-hidden="true"
                        className="h-7 w-7 rounded-full bg-primary/10 text-primary flex items-center justify-center text-xs font-semibold shrink-0"
                      >
                        {person.name[0]?.toUpperCase() ?? "?"}
                      </span>
                      <div className="min-w-0">
                        <div className="flex items-center gap-1.5 flex-wrap">
                          <span className="text-sm font-medium text-foreground truncate">
                            {person.name}
                          </span>
                          {person.github_login && (
                            <span className="font-mono text-[11px] text-muted-foreground">
                              @{person.github_login}
                            </span>
                          )}
                        </div>
                      </div>
                    </div>
                    <span className="text-xs text-muted-foreground shrink-0">
                      {formatRelativeTime(person.last_active_at)}
                    </span>
                  </li>
                ))}
              </ul>
            )}

            {overview.all_time_contributors_count > 0 && (
              <div className="pt-2 border-t border-border/50 flex justify-end">
                <button
                  type="button"
                  onClick={onOpenPeople}
                  className="inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring rounded"
                >
                  <span>See who knows what</span>
                  <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </div>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

function formatGapSummary(days: number): string {
  if (days >= 14) {
    const weeks = Math.max(2, Math.floor(days / 7));
    return `No commits for ${plural(weeks, "week")}`;
  }
  return `No commits for ${plural(days, "day")}`;
}

function ProjectTimelineView({
  workspace,
  timeline,
}: {
  workspace: string;
  timeline: ProjectTimelineResponse;
}) {
  const queryClient = useQueryClient();
  const [selectedTheme, setSelectedTheme] = useState<string>("all");
  const [selectedPerson, setSelectedPerson] = useState<string>("all");
  const [expandedCards, setExpandedCards] = useState<Record<string, boolean>>({});
  const [backfilling, setBackfilling] = useState(false);
  const [backfillNotice, setBackfillNotice] = useState<string | null>(null);
  const [backfillError, setBackfillError] = useState<string | null>(null);

  useEffect(() => {
    setSelectedTheme("all");
    setSelectedPerson("all");
    setExpandedCards({});
    setBackfillNotice(null);
    setBackfillError(null);
  }, [timeline.project_id]);

  const handleBackfillFiles = async () => {
    setBackfilling(true);
    setBackfillNotice(null);
    setBackfillError(null);
    try {
      const res = await graphApi.backfillCommitFiles(workspace, timeline.project_id);
      if (res.stopped_for_rate_limit) {
        setBackfillNotice(
          `Fetched ${plural(res.commits_updated, "commit")}. Paused to protect GitHub rate limit (${res.remaining_missing_commits} still missing).`
        );
      } else {
        setBackfillNotice(
          `Fetched file lists for ${plural(res.commits_updated, "commit")} and linked ${plural(res.prs_updated, "PR")}.`
        );
      }
      await queryClient.invalidateQueries({
        queryKey: ["graph-timeline", workspace, timeline.project_id],
      });
    } catch {
      setBackfillError("Could not fetch missing file lists right now. Check your GitHub connection and try again.");
    } finally {
      setBackfilling(false);
    }
  };

  const toggleCardCommits = (key: string) => {
    setExpandedCards((prev) => ({ ...prev, [key]: !prev[key] }));
  };

      const filteredItems = useMemo(
    () => filterTimelineItemsBySelection(timeline.items, selectedTheme, selectedPerson),
    [timeline.items, selectedTheme, selectedPerson]
  );

  const visibleCommitCount = useMemo(
    () =>
      filteredItems.reduce(
        (total, item) => (item.kind === "period" ? total + item.commit_count : total),
        0
      ),
    [filteredItems]
  );

  const formatShortDate = (isoDate: string) => {
    const parsed = new Date(`${isoDate}T00:00:00Z`);
    if (Number.isNaN(parsed.getTime())) return isoDate;
    return parsed.toLocaleDateString("en-US", {
      month: "short",
      day: "numeric",
      year: "numeric",
      timeZone: "UTC",
    });
  };

  if (timeline.total_commits === 0) {
    return (
      <Card className="border-dashed">
        <CardContent className="py-16 px-6 text-center max-w-lg mx-auto space-y-3">
          <CalendarClock className="h-8 w-8 text-primary mx-auto" />
          <h3 className="text-lg font-semibold text-foreground">No commit history synced yet</h3>
          <p className="text-sm text-muted-foreground">
            Sync {timeline.project_name} on the Projects page to group commits into themes and build the timeline.
          </p>
          <Button asChild variant="outline" size="sm">
            <Link href={`/${workspace}/projects`}>Go to Projects</Link>
          </Button>
        </CardContent>
      </Card>
    );
  }

  return (
    <div className="space-y-5">
      {timeline.missing_files_count > 0 && (
        <Card className="border-[var(--theme-amber)]/40 bg-[var(--theme-amber-soft)]">
          <CardContent className="p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div className="text-sm text-foreground">
              <span className="font-semibold">
                {plural(timeline.missing_files_count, "older commit")}
              </span>{" "}
              {timeline.missing_files_count === 1 ? "is" : "are"} missing changed-file lists from an earlier sync. Fetching those files improves theme grouping while respecting GitHub rate limits.
            </div>
            <Button
              size="sm"
              variant="outline"
              disabled={backfilling}
              onClick={() => void handleBackfillFiles()}
              className="shrink-0"
            >
              {backfilling
                ? "Fetching files..."
                : `Fetch Missing Files (${timeline.missing_files_count})`}
            </Button>
          </CardContent>
        </Card>
      )}

      {backfillNotice && <Alert variant="info">{backfillNotice}</Alert>}
      {backfillError && <Alert variant="error">{backfillError}</Alert>}

      {/* Single clean filter bar */}
      <Card>
        <CardContent className="p-4 flex flex-col md:flex-row md:items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-3">
            <div className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-muted-foreground">
              <Filter className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Filter</span>
            </div>

            <div className="flex items-center gap-2 min-w-0">
              <label
                htmlFor="timeline-theme-filter"
                className="text-xs font-medium text-muted-foreground shrink-0"
              >
                Theme
              </label>
              <select
                id="timeline-theme-filter"
                value={selectedTheme}
                onChange={(e) => setSelectedTheme(e.target.value)}
                className="h-9 max-w-[220px] sm:max-w-xs rounded-lg border bg-card px-2.5 text-xs font-medium text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <option value="all">
                  All themes ({timeline.filters.themes.length})
                </option>
                {timeline.filters.themes.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.label} ({t.commit_count})
                  </option>
                ))}
              </select>
            </div>

            <div className="flex items-center gap-2 min-w-0">
              <label
                htmlFor="timeline-person-filter"
                className="text-xs font-medium text-muted-foreground shrink-0"
              >
                Person
              </label>
              <select
                id="timeline-person-filter"
                value={selectedPerson}
                onChange={(e) => setSelectedPerson(e.target.value)}
                className="h-9 max-w-[220px] sm:max-w-xs rounded-lg border bg-card px-2.5 text-xs font-medium text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <option value="all">
                  All people ({timeline.filters.people.length})
                </option>
                {timeline.filters.people.map((person) => (
                  <option key={person.id} value={person.id}>
                    {person.name}
                    {person.github_login ? ` (@${person.github_login})` : ""}
                  </option>
                ))}
              </select>
            </div>

            {(selectedTheme !== "all" || selectedPerson !== "all") && (
              <Button
                size="sm"
                variant="ghost"
                className="h-9 px-2.5 text-xs"
                onClick={() => {
                  setSelectedTheme("all");
                  setSelectedPerson("all");
                }}
              >
                Clear
              </Button>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
            <span>
              Showing <strong className="text-foreground">{plural(visibleCommitCount, "commit")}</strong>
            </span>
            <span aria-hidden="true">·</span>
            <TermHint
              term={`${plural(timeline.other_commits_count, "commit")} in Other`}
              explanation='Commits with vague messages (like "New changes") and no clear file or PR link stay collapsed under "Other" rather than guessed.'
            />
          </div>
        </CardContent>
      </Card>

      {filteredItems.length === 0 ? (
        <Card className="border-dashed">
          <CardContent className="py-12 text-center text-sm text-muted-foreground">
            No timeline activity matches the current theme and contributor filters.
          </CardContent>
        </Card>
      ) : (
        <ol
          aria-label="Project commit timeline, newest first"
          className="relative ml-2 sm:ml-3 border-l-2 border-border/80 pl-5 sm:pl-7 space-y-6"
        >
          {filteredItems.map((item) => {
            if (item.kind === "gap") {
              return (
                <li key={item.id} className="relative py-0.5">
                  <span
                    aria-hidden="true"
                    className="absolute -left-[27px] sm:-left-[35px] top-1/2 -translate-y-1/2 h-3 w-3 rounded-full border-2 border-[var(--theme-amber)] bg-background"
                  />
                  <div className="inline-flex flex-wrap items-center gap-x-2 gap-y-0.5 rounded-full border border-dashed border-[var(--theme-amber)]/40 bg-[var(--theme-amber-soft)] px-3 py-1 text-xs text-foreground">
                    <PauseCircle className="h-3.5 w-3.5 text-[var(--theme-amber)] shrink-0" aria-hidden="true" />
                    <span className="font-medium">{formatGapSummary(item.days)}</span>
                    <span className="text-muted-foreground">
                      ({formatShortDate(item.start_date)} – {formatShortDate(item.end_date)})
                    </span>
                  </div>
                </li>
              );
            }

            return (
              <li key={item.id} className="relative space-y-3">
                <span
                  aria-hidden="true"
                  className="absolute -left-[27px] sm:-left-[35px] top-1 h-3 w-3 rounded-full border-2 border-background bg-primary ring-2 ring-primary/20"
                />

                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <h3 className="text-sm font-semibold tracking-tight text-foreground">
                    {item.label}
                  </h3>
                  <span className="text-xs text-muted-foreground">
                    {plural(item.commit_count, "commit")}
                  </span>
                </div>

                <div className="space-y-2.5">
                  {item.themes.map((card) => {
                    const cardKey = `${item.id}::${card.theme_id}`;
                    const panelId = `timeline-commits-${cardKey.replace(/[^a-zA-Z0-9_-]/g, "-")}`;
                    const isExpanded = Boolean(expandedCards[cardKey]);
                    const isOther = card.theme_id === "other";
                    const themeAccent = getThemeAccent(card.theme_id);
                    const dateLabel =
                      card.date_start === card.date_end
                        ? formatShortDate(card.date_start)
                        : `${formatShortDate(card.date_start)} – ${formatShortDate(card.date_end)}`;

                    if (isOther) {
                      return (
                        <Card
                          key={cardKey}
                          className="border-dashed bg-secondary/20 text-muted-foreground"
                        >
                          <CardContent className="p-3 sm:px-4 sm:py-2.5 space-y-2.5">
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div className="flex flex-wrap items-center gap-2 min-w-0">
                                <span
                                  className="inline-flex items-center gap-1.5 rounded-full border border-border bg-secondary/60 px-2.5 py-0.5 text-xs font-medium text-muted-foreground"
                                >
                                  <span
                                    aria-hidden="true"
                                    className="h-2 w-2 rounded-full shrink-0"
                                    style={{ backgroundColor: themeAccent.colorVar }}
                                  />
                                  <span>{card.label}</span>
                                </span>
                                <span className="text-xs text-muted-foreground">
                                  {dateLabel}
                                </span>
                              </div>

                              <div className="flex items-center gap-3 shrink-0">
                                <span className="text-xs font-medium text-muted-foreground">
                                  {plural(card.commit_count, "commit")}
                                </span>
                                <button
                                  type="button"
                                  aria-expanded={isExpanded}
                                  aria-controls={panelId}
                                  onClick={() => toggleCardCommits(cardKey)}
                                  className="inline-flex min-h-[32px] items-center gap-1 rounded-md px-2 text-xs font-medium text-muted-foreground hover:text-foreground hover:bg-secondary/60 focus-visible:outline-2 focus-visible:outline-ring focus-visible:outline-offset-2"
                                >
                                  {isExpanded ? (
                                    <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                                  ) : (
                                    <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                                  )}
                                  <span>{isExpanded ? "Hide" : "Show"}</span>
                                </button>
                              </div>
                            </div>

                            {isExpanded && (
                              <div id={panelId} className="pt-2 border-t border-border/60 space-y-2">
                                <p className="text-xs text-muted-foreground">{card.summary}</p>
                                <div className="space-y-1.5">
                                  {card.commits.map((c) => (
                                    <div
                                      key={c.sha}
                                      className="rounded-lg border bg-background/80 px-3 py-2 text-xs space-y-1.5"
                                    >
                                      <div className="flex flex-wrap items-start justify-between gap-2">
                                        <div className="min-w-0 flex-1 space-y-0.5">
                                          <div className="font-medium text-foreground break-words">
                                            {c.first_line}
                                          </div>
                                          <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-muted-foreground">
                                            <span>{c.author_name}</span>
                                            <span aria-hidden="true">·</span>
                                            <span>{formatShortDate(c.committed_at.slice(0, 10))}</span>
                                            {!c.files_fetched && (
                                              <>
                                                <span aria-hidden="true">·</span>
                                                <span className="text-[var(--theme-amber)]">
                                                  changed files not fetched yet
                                                </span>
                                              </>
                                            )}
                                          </div>
                                        </div>

                                        {c.github_url ? (
                                          <a
                                            href={c.github_url}
                                            target="_blank"
                                            rel="noopener noreferrer"
                                            aria-label={`View commit ${c.short_sha} on GitHub`}
                                            className="inline-flex min-h-[28px] items-center gap-1 rounded border bg-card px-2 py-0.5 font-mono text-[11px] text-primary hover:underline focus-visible:outline-2 focus-visible:outline-ring focus-visible:outline-offset-2 shrink-0"
                                          >
                                            <span>{c.short_sha}</span>
                                            <ExternalLink className="h-2.5 w-2.5" aria-hidden="true" />
                                          </a>
                                        ) : (
                                          <span className="rounded border bg-card px-2 py-0.5 font-mono text-[11px] text-muted-foreground shrink-0">
                                            {c.short_sha}
                                          </span>
                                        )}
                                      </div>

                                      {c.changed_files.length > 0 && (
                                        <div className="flex flex-wrap gap-1">
                                          {c.changed_files.slice(0, 6).map((f) => (
                                            <span
                                              key={f}
                                              className="rounded bg-secondary px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground"
                                            >
                                              {f}
                                            </span>
                                          ))}
                                          {c.changed_files_total > 6 && (
                                            <span className="rounded bg-secondary px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
                                              +{c.changed_files_total - 6} files
                                            </span>
                                          )}
                                        </div>
                                      )}
                                    </div>
                                  ))}
                                </div>
                              </div>
                            )}
                          </CardContent>
                        </Card>
                      );
                    }

                    const isNoPr = card.related_prs.length === 0;

                    return (
                      <Card
                        key={cardKey}
                        className="relative overflow-hidden transition-colors"
                      >
                        <div
                          aria-hidden="true"
                          className="absolute inset-y-0 left-0 w-[3px]"
                          style={{ backgroundColor: themeAccent.colorVar }}
                        />
                        <CardContent className="p-3.5 sm:p-4 pl-4 sm:pl-5 space-y-2.5">
                          <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-2">
                            <div className="space-y-1 min-w-0">
                              <div className="flex flex-wrap items-center gap-2">
                                <span
                                  className="inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-semibold"
                                  style={{
                                    backgroundColor: themeAccent.softBgVar,
                                    color: themeAccent.colorVar,
                                  }}
                                >
                                  <span
                                    aria-hidden="true"
                                    className="h-2 w-2 rounded-full shrink-0"
                                    style={{ backgroundColor: themeAccent.colorVar }}
                                  />
                                  <span>{card.label}</span>
                                </span>

                                {isNoPr && (
                                  <span className="rounded-full bg-secondary px-2 py-0.5 text-[11px] font-medium text-muted-foreground">
                                    No PR
                                  </span>
                                )}
                              </div>

                              <p className="text-xs sm:text-sm text-foreground/90 leading-snug">
                                {card.summary}
                              </p>
                            </div>

                            <div className="flex sm:flex-col items-center sm:items-end justify-between gap-1 text-xs text-muted-foreground shrink-0">
                              <span>{dateLabel}</span>
                              <span className="font-semibold text-foreground">
                                {plural(card.commit_count, "commit")}
                              </span>
                            </div>
                          </div>

                          <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5">
                            <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                              {card.people.map((person) => (
                                <span
                                  key={person.id}
                                  className="inline-flex items-center gap-1 rounded-md border bg-secondary/40 px-2 py-0.5 text-[11px] text-foreground"
                                >
                                  <UserRound className="h-3 w-3 text-muted-foreground" aria-hidden="true" />
                                  <span>{person.name}</span>
                                </span>
                              ))}

                              {card.related_prs.map((pr) =>
                                pr.url ? (
                                  <a
                                    key={pr.number}
                                    href={pr.url}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    aria-label={`Pull request #${pr.number} (${pr.state}) on GitHub`}
                                    className="inline-flex min-h-[26px] items-center gap-1 rounded-md border border-[var(--theme-forest)]/30 bg-[var(--theme-forest-soft)] px-2 py-0.5 text-[11px] font-medium text-[var(--theme-forest)] hover:underline focus-visible:outline-2 focus-visible:outline-ring focus-visible:outline-offset-2"
                                  >
                                    <GitPullRequest className="h-3 w-3" aria-hidden="true" />
                                    <span>
                                      PR #{pr.number} · {pr.state}
                                    </span>
                                    <ExternalLink className="h-2.5 w-2.5" aria-hidden="true" />
                                  </a>
                                ) : (
                                  <span
                                    key={pr.number}
                                    className="inline-flex items-center gap-1 rounded-md border border-[var(--theme-forest)]/30 bg-[var(--theme-forest-soft)] px-2 py-0.5 text-[11px] font-medium text-[var(--theme-forest)]"
                                  >
                                    <GitPullRequest className="h-3 w-3" aria-hidden="true" />
                                    <span>
                                      PR #{pr.number} · {pr.state}
                                    </span>
                                  </span>
                                )
                              )}

                              {card.related_issues.map((issue) =>
                                issue.url ? (
                                  <a
                                    key={issue.issue_key}
                                    href={issue.url}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    aria-label={`Issue ${issue.issue_key} (${issue.status}) on GitHub`}
                                    className="inline-flex min-h-[26px] items-center gap-1 rounded-md border border-[var(--theme-crimson)]/30 bg-[var(--theme-crimson-soft)] px-2 py-0.5 text-[11px] font-medium text-[var(--theme-crimson)] hover:underline focus-visible:outline-2 focus-visible:outline-ring focus-visible:outline-offset-2"
                                  >
                                    <CircleDot className="h-3 w-3" aria-hidden="true" />
                                    <span>
                                      Issue {issue.issue_key} · {issue.status}
                                    </span>
                                    <ExternalLink className="h-2.5 w-2.5" aria-hidden="true" />
                                  </a>
                                ) : (
                                  <span
                                    key={issue.issue_key}
                                    className="inline-flex items-center gap-1 rounded-md border border-[var(--theme-crimson)]/30 bg-[var(--theme-crimson-soft)] px-2 py-0.5 text-[11px] font-medium text-[var(--theme-crimson)]"
                                  >
                                    <CircleDot className="h-3 w-3" aria-hidden="true" />
                                    <span>
                                      Issue {issue.issue_key} · {issue.status}
                                    </span>
                                  </span>
                                )
                              )}
                            </div>

                            <button
                              type="button"
                              aria-expanded={isExpanded}
                              aria-controls={panelId}
                              onClick={() => toggleCardCommits(cardKey)}
                              className="inline-flex min-h-[32px] items-center gap-1 rounded-md px-2 text-xs font-medium text-primary hover:bg-primary/10 focus-visible:outline-2 focus-visible:outline-ring focus-visible:outline-offset-2 shrink-0"
                            >
                              {isExpanded ? (
                                <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                              ) : (
                                <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                              )}
                              <span>
                                {isExpanded
                                  ? `Hide ${plural(card.commits.length, "commit")}`
                                  : `Show ${plural(card.commits.length, "commit")}`}
                              </span>
                            </button>
                          </div>

                          {isExpanded && (
                            <div id={panelId} className="mt-2 pt-2.5 border-t border-border/60 space-y-2">
                              {card.commits.map((c) => (
                                <div
                                  key={c.sha}
                                  className="rounded-lg border bg-background/80 px-3 py-2 text-xs space-y-1.5"
                                >
                                  <div className="flex flex-wrap items-start justify-between gap-2">
                                    <div className="min-w-0 flex-1 space-y-0.5">
                                      <div className="font-medium text-foreground break-words">
                                        {c.first_line}
                                      </div>
                                      <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-muted-foreground">
                                        <span>{c.author_name}</span>
                                        <span aria-hidden="true">·</span>
                                        <span>{formatShortDate(c.committed_at.slice(0, 10))}</span>
                                        {!c.files_fetched && (
                                          <>
                                            <span aria-hidden="true">·</span>
                                            <span className="text-[var(--theme-amber)]">
                                              changed files not fetched yet
                                            </span>
                                          </>
                                        )}
                                      </div>
                                    </div>

                                    {c.github_url ? (
                                      <a
                                        href={c.github_url}
                                        target="_blank"
                                        rel="noopener noreferrer"
                                        aria-label={`View commit ${c.short_sha} on GitHub`}
                                        className="inline-flex min-h-[28px] items-center gap-1 rounded border bg-card px-2 py-0.5 font-mono text-[11px] text-primary hover:underline focus-visible:outline-2 focus-visible:outline-ring focus-visible:outline-offset-2 shrink-0"
                                      >
                                        <span>{c.short_sha}</span>
                                        <ExternalLink className="h-2.5 w-2.5" aria-hidden="true" />
                                      </a>
                                    ) : (
                                      <span className="rounded border bg-card px-2 py-0.5 font-mono text-[11px] text-muted-foreground shrink-0">
                                        {c.short_sha}
                                      </span>
                                    )}
                                  </div>

                                  {c.changed_files.length > 0 && (
                                    <div className="flex flex-wrap gap-1">
                                      {c.changed_files.slice(0, 6).map((f) => (
                                        <span
                                          key={f}
                                          className="rounded bg-secondary px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground"
                                        >
                                          {f}
                                        </span>
                                      ))}
                                      {c.changed_files_total > 6 && (
                                        <span className="rounded bg-secondary px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
                                          +{c.changed_files_total - 6} files
                                        </span>
                                      )}
                                    </div>
                                  )}
                                </div>
                              ))}
                            </div>
                          )}
                        </CardContent>
                      </Card>
                    );
                  })}
                </div>
              </li>
            );
          })}
        </ol>
      )}
    </div>
  );
}

function getPersonDomId(personId: string): string {
  return `person-card-${personId.replace(/[^a-zA-Z0-9_-]/g, "-")}`;
}

function PersonContributionCard({
  person,
  isExpanded,
  isHighlighted,
  onToggleCommits,
}: {
  person: PersonProfile;
  isExpanded: boolean;
  isHighlighted?: boolean;
  onToggleCommits: () => void;
}) {
  const cardId = getPersonDomId(person.id);
  const panelId = `person-commits-${person.id.replace(/[^a-zA-Z0-9_-]/g, "-")}`;
  const lastActiveDate = new Date(person.last_active_at).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  });

  const formatCommitDate = (iso: string) => {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso.slice(0, 10);
    return d.toLocaleDateString("en-US", {
      month: "short",
      day: "numeric",
      year: "numeric",
    });
  };

  return (
    <Card
      id={cardId}
      tabIndex={-1}
      className={cn(
        "transition-all focus:outline-none",
        isHighlighted && "ring-2 ring-primary/50 border-primary/50"
      )}
    >
      <CardContent className="p-4 space-y-3">
        <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-2">
          <div className="flex items-start gap-3 min-w-0">
            <span
              aria-hidden="true"
              className="h-9 w-9 rounded-full bg-primary/12 text-primary flex items-center justify-center text-sm font-bold shrink-0 mt-0.5"
            >
              {person.name[0]?.toUpperCase() ?? "?"}
            </span>
            <div className="min-w-0 space-y-0.5">
              <div className="flex flex-wrap items-center gap-2">
                <h4 className="text-sm font-semibold text-foreground">{person.name}</h4>
                {person.github_url ? (
                  <a
                    href={person.github_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    aria-label={`${person.name} on GitHub (@${person.github_login})`}
                    className="inline-flex items-center gap-1 font-mono text-xs text-primary hover:underline focus-visible:outline-2 focus-visible:outline-ring focus-visible:outline-offset-2 rounded"
                  >
                    <span>@{person.github_login}</span>
                    <ExternalLink className="h-3 w-3" aria-hidden="true" />
                  </a>
                ) : (
                  <span className="text-[11px] text-muted-foreground">
                    Local Git author (no GitHub link yet)
                  </span>
                )}
                {person.merged && (
                  <span className="rounded-full bg-primary/10 px-2 py-0.5 text-[10px] font-medium text-primary">
                    Merged identity
                  </span>
                )}
              </div>
              <p className="text-xs sm:text-sm text-muted-foreground leading-snug">
                {person.recent_work_summary}
              </p>
            </div>
          </div>

          <div className="text-xs text-muted-foreground shrink-0 sm:text-right pl-12 sm:pl-0">
            <div className="font-medium text-foreground">
              Active {formatRelativeTime(person.last_active_at)}
            </div>
            <div>{lastActiveDate}</div>
          </div>
        </div>

        {(person.themes.length > 0 || person.prs.length > 0 || person.issues.length > 0) && (
          <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
            {person.themes.map((theme) => {
              const accent = getThemeAccent(theme.theme_id);
              return (
                <span
                  key={theme.theme_id}
                  className="inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11px] font-semibold"
                  style={{ backgroundColor: accent.softBgVar, color: accent.colorVar }}
                >
                  <span
                    aria-hidden="true"
                    className="h-2 w-2 rounded-full shrink-0"
                    style={{ backgroundColor: accent.colorVar }}
                  />
                  <span>{theme.label}</span>
                </span>
              );
            })}

            {person.prs.map((pr) =>
              pr.url ? (
                <a
                  key={pr.number}
                  href={pr.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  aria-label={`Pull request #${pr.number} (${pr.state}) on GitHub`}
                  className="inline-flex min-h-[26px] items-center gap-1 rounded-md border border-[var(--theme-forest)]/30 bg-[var(--theme-forest-soft)] px-2 py-0.5 text-[11px] font-medium text-[var(--theme-forest)] hover:underline focus-visible:outline-2 focus-visible:outline-ring focus-visible:outline-offset-2"
                >
                  <GitPullRequest className="h-3 w-3" aria-hidden="true" />
                  <span>
                    PR #{pr.number} · {pr.state}
                  </span>
                  <ExternalLink className="h-2.5 w-2.5" aria-hidden="true" />
                </a>
              ) : (
                <span
                  key={pr.number}
                  className="inline-flex items-center gap-1 rounded-md border border-[var(--theme-forest)]/30 bg-[var(--theme-forest-soft)] px-2 py-0.5 text-[11px] font-medium text-[var(--theme-forest)]"
                >
                  <GitPullRequest className="h-3 w-3" aria-hidden="true" />
                  <span>
                    PR #{pr.number} · {pr.state}
                  </span>
                </span>
              )
            )}

            {person.issues.map((issue) =>
              issue.url ? (
                <a
                  key={issue.issue_key}
                  href={issue.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  aria-label={`Issue ${issue.issue_key} (${issue.status}) on GitHub`}
                  className="inline-flex min-h-[26px] items-center gap-1 rounded-md border border-[var(--theme-crimson)]/30 bg-[var(--theme-crimson-soft)] px-2 py-0.5 text-[11px] font-medium text-[var(--theme-crimson)] hover:underline focus-visible:outline-2 focus-visible:outline-ring focus-visible:outline-offset-2"
                >
                  <CircleDot className="h-3 w-3" aria-hidden="true" />
                  <span>
                    Issue {issue.issue_key} · {issue.status}
                  </span>
                  <ExternalLink className="h-2.5 w-2.5" aria-hidden="true" />
                </a>
              ) : (
                <span
                  key={issue.issue_key}
                  className="inline-flex items-center gap-1 rounded-md border border-[var(--theme-crimson)]/30 bg-[var(--theme-crimson-soft)] px-2 py-0.5 text-[11px] font-medium text-[var(--theme-crimson)]"
                >
                  <CircleDot className="h-3 w-3" aria-hidden="true" />
                  <span>
                    Issue {issue.issue_key} · {issue.status}
                  </span>
                </span>
              )
            )}
          </div>
        )}

        {person.recent_commits.length > 0 && (
          <div className="pt-1 border-t border-border/60">
            <button
              type="button"
              aria-expanded={isExpanded}
              aria-controls={panelId}
              onClick={onToggleCommits}
              className="inline-flex min-h-[32px] items-center gap-1 rounded-md px-2 text-xs font-medium text-primary hover:bg-primary/10 focus-visible:outline-2 focus-visible:outline-ring focus-visible:outline-offset-2"
            >
              {isExpanded ? (
                <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              <span>
                {isExpanded
                  ? person.has_older_commits
                    ? `Hide latest ${person.recent_commits.length} commits`
                    : "Hide recent commits"
                  : person.has_older_commits
                  ? `Show latest ${person.recent_commits.length} commits`
                  : "Show recent commits"}
              </span>
            </button>

            {isExpanded && (
              <div id={panelId} className="mt-2 space-y-2">
                {person.has_older_commits && (
                  <p className="text-[11px] text-muted-foreground px-1">
                    Showing the latest {person.recent_commits.length} commits. See Timeline or Graph for earlier commit history.
                  </p>
                )}
                {person.recent_commits.map((c) => {
                  const isOther = c.theme_id === "other";
                  const themeAccent = getThemeAccent(c.theme_id);
                  return (
                    <div
                      key={c.sha}
                      className="rounded-lg border bg-background/80 px-3 py-2 text-xs space-y-1.5"
                    >
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div className="min-w-0 flex-1 space-y-1">
                          <div className="font-medium text-foreground break-words">
                            {c.first_line}
                          </div>
                          <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
                            <span>{formatCommitDate(c.committed_at)}</span>
                            {!isOther && (
                              <span
                                className="inline-flex items-center gap-1 rounded-full px-2 py-0.2 text-[10px] font-medium"
                                style={{
                                  backgroundColor: themeAccent.softBgVar,
                                  color: themeAccent.colorVar,
                                }}
                              >
                                {c.theme_label}
                              </span>
                            )}
                          </div>
                        </div>

                        {c.github_url ? (
                          <a
                            href={c.github_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            aria-label={`View commit ${c.short_sha} on GitHub`}
                            className="inline-flex min-h-[28px] items-center gap-1 rounded border bg-card px-2 py-0.5 font-mono text-[11px] text-primary hover:underline focus-visible:outline-2 focus-visible:outline-ring focus-visible:outline-offset-2 shrink-0"
                          >
                            <span>{c.short_sha}</span>
                            <ExternalLink className="h-2.5 w-2.5" aria-hidden="true" />
                          </a>
                        ) : (
                          <span className="rounded border bg-card px-2 py-0.5 font-mono text-[11px] text-muted-foreground shrink-0">
                            {c.short_sha}
                          </span>
                        )}
                      </div>

                      {c.changed_files.length > 0 && (
                        <div className="flex flex-wrap gap-1">
                          {c.changed_files.slice(0, 6).map((f) => (
                            <span
                              key={f}
                              className="rounded bg-secondary px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground"
                            >
                              {f}
                            </span>
                          ))}
                          {c.changed_files_total > 6 && (
                            <span className="rounded bg-secondary px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
                              +{c.changed_files_total - 6} files
                            </span>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function ProjectPeopleView({
  workspace,
  people,
}: {
  workspace: string;
  people: ProjectPeopleResponse;
}) {
  const queryClient = useQueryClient();
  const [resolvingId, setResolvingId] = useState<string | null>(null);
  const [expandedPeople, setExpandedPeople] = useState<Record<string, boolean>>({});
  const [highlightedPersonId, setHighlightedPersonId] = useState<string | null>(null);
  const [identityStatusNotice, setIdentityStatusNotice] = useState<string | null>(null);
  const [identityError, setIdentityError] = useState<string | null>(null);

  useEffect(() => {
    setExpandedPeople({});
    setHighlightedPersonId(null);
    setIdentityStatusNotice(null);
    setIdentityError(null);
  }, [people.project_id]);

  const handleResolveIdentity = async (
    sourceKey: string,
    targetKey: string,
    action: "confirm" | "dismiss" | "undo"
  ) => {
    const pairId = `${sourceKey}::${targetKey}`;
    setResolvingId(pairId);
    setIdentityStatusNotice(null);
    setIdentityError(null);
    try {
      await graphApi.resolveIdentityMatch(workspace, people.project_id, {
        source_key: sourceKey,
        target_key: targetKey,
        action,
      });
      const keys = getIdentityInvalidationKeys(workspace, people.project_id);
      await Promise.all(
        keys.map((queryKey) => queryClient.invalidateQueries({ queryKey }))
      );
      await Promise.all(
        keys.map((queryKey) => queryClient.refetchQueries({ queryKey }))
      );
      if (action === "confirm") {
        setIdentityStatusNotice("Merged identities and updated names and counts across all views.");
      } else if (action === "dismiss") {
        setIdentityStatusNotice("Saved choice to keep these identities separate across all views.");
      } else {
        setIdentityStatusNotice("Undid identity choice and restored original names and counts across all views.");
      }
    } catch {
      setIdentityError("Could not save identity resolution. Please check your connection and try again.");
    } finally {
      setResolvingId(null);
    }
  };

  const openPersonDetails = (personId: string) => {
    setExpandedPeople((prev) => ({ ...prev, [personId]: true }));
    setHighlightedPersonId(personId);
    window.setTimeout(() => {
      const el = document.getElementById(getPersonDomId(personId));
      if (el) {
        el.scrollIntoView({ behavior: "smooth", block: "center" });
        el.focus({ preventScroll: true });
      }
    }, 30);
  };

  const togglePersonCommits = (personId: string) => {
    setExpandedPeople((prev) => ({ ...prev, [personId]: !prev[personId] }));
  };

  const hasAnyPeople =
    people.active_people.length > 0 || people.earlier_people.length > 0;

  if (!hasAnyPeople) {
    return (
      <Card className="border-dashed">
        <CardContent className="py-16 px-6 text-center max-w-lg mx-auto space-y-3">
          <Users className="h-8 w-8 text-primary mx-auto" />
          <h3 className="text-lg font-semibold text-foreground">No contributors synced yet</h3>
          <p className="text-sm text-muted-foreground">
            Sync {people.project_name} on the Projects page to see who is working on each area.
          </p>
          <Button asChild variant="outline" size="sm">
            <Link href={`/${workspace}/projects`}>Go to Projects</Link>
          </Button>
        </CardContent>
      </Card>
    );
  }

  return (
    <div className="space-y-5">
      {identityStatusNotice && <Alert variant="info">{identityStatusNotice}</Alert>}
      {identityError && <Alert variant="error">{identityError}</Alert>}

      {(people.uncertain_identity_matches.length > 0 ||
        people.resolved_identity_matches.length > 0) && (
        <Card className="border-[var(--theme-amber)]/40 bg-[var(--theme-amber-soft)]">
          <CardHeader className="pb-2">
            <CardTitle className="text-sm font-semibold text-foreground">
              Contributor Identity Matches
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-2.5">
            {people.uncertain_identity_matches.map((match) => {
              const pairId = `${match.source_key}::${match.target_key}`;
              const busy = resolvingId === pairId;
              return (
                <div
                  key={pairId}
                  className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 rounded-xl border bg-card px-3.5 py-2.5"
                >
                  <div className="min-w-0">
                    <div className="text-sm font-medium text-foreground">
                      Are <span className="font-semibold">{match.primary_name}</span>
                      {match.primary_login ? ` (@${match.primary_login})` : ""} and{" "}
                      <span className="font-semibold">{match.secondary_name}</span>
                      {match.secondary_login ? ` (@${match.secondary_login})` : ""} the same person?
                    </div>
                    <p className="text-xs text-muted-foreground mt-0.5">{match.reason}</p>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    <Button
                      size="sm"
                      disabled={busy}
                      onClick={() =>
                        void handleResolveIdentity(match.source_key, match.target_key, "confirm")
                      }
                    >
                      Confirm Merge
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={busy}
                      onClick={() =>
                        void handleResolveIdentity(match.source_key, match.target_key, "dismiss")
                      }
                    >
                      Keep Separate
                    </Button>
                  </div>
                </div>
              );
            })}

            {people.resolved_identity_matches.map((saved) => {
              const pairId = `${saved.source_key}::${saved.target_key}`;
              const busy = resolvingId === pairId;
              return (
                <div
                  key={`saved-${pairId}`}
                  className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 rounded-xl border border-dashed bg-card/80 px-3.5 py-2 text-xs"
                >
                  <div className="text-muted-foreground">
                    {saved.status === "confirmed" ? (
                      <>
                        Merged{" "}
                        <span className="font-medium text-foreground">{saved.primary_name}</span>{" "}
                        and{" "}
                        <span className="font-medium text-foreground">{saved.secondary_name}</span>
                      </>
                    ) : (
                      <>
                        Kept{" "}
                        <span className="font-medium text-foreground">{saved.primary_name}</span>{" "}
                        and{" "}
                        <span className="font-medium text-foreground">{saved.secondary_name}</span>{" "}
                        separate
                      </>
                    )}
                  </div>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={busy}
                    className="h-7 px-2.5 text-xs shrink-0"
                    onClick={() =>
                      void handleResolveIdentity(saved.source_key, saved.target_key, "undo")
                    }
                  >
                    Undo
                  </Button>
                </div>
              );
            })}
          </CardContent>
        </Card>
      )}

      {people.who_knows_what.length > 0 && (
        <Card>
          <CardHeader className="pb-3 space-y-1">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <CardTitle className="text-sm font-semibold flex items-center gap-2">
                <Compass className="h-4 w-4 text-primary" aria-hidden="true" />
                <span>Who knows what</span>
              </CardTitle>
              <span className="text-xs text-muted-foreground">
                Areas with one contributor shown first
              </span>
            </div>
            <p className="text-xs text-muted-foreground">
              Based on classified commits only. Unclassified commits are not included.
            </p>
          </CardHeader>
          <CardContent className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {people.who_knows_what.map((item) => {
              const accent = getThemeAccent(item.theme_id);
              return (
                <div
                  key={item.theme_id}
                  className="rounded-xl border bg-card/80 p-3 space-y-2"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span
                      className="inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-semibold"
                      style={{ backgroundColor: accent.softBgVar, color: accent.colorVar }}
                    >
                      <span
                        aria-hidden="true"
                        className="h-2 w-2 rounded-full shrink-0"
                        style={{ backgroundColor: accent.colorVar }}
                      />
                      <span>{item.label}</span>
                    </span>

                    {item.single_contributor && (
                      <span className="rounded-full border border-[var(--theme-amber)]/35 bg-[var(--theme-amber-soft)] px-2 py-0.5 text-[11px] font-medium text-[var(--theme-amber)]">
                        Single contributor
                      </span>
                    )}
                  </div>

                  <div className="flex flex-wrap items-center gap-1.5">
                    {item.people.map((person) => (
                      <button
                        key={person.id}
                        type="button"
                        onClick={() => openPersonDetails(person.id)}
                        className="inline-flex min-h-[28px] items-center gap-1 rounded-md border bg-secondary/40 px-2 py-0.5 text-xs text-foreground hover:text-primary hover:border-primary/40 hover:bg-primary/5 focus-visible:outline-2 focus-visible:outline-ring focus-visible:outline-offset-2 transition-colors"
                      >
                        <UserRound className="h-3 w-3 text-muted-foreground" aria-hidden="true" />
                        <span>{person.name}</span>
                      </button>
                    ))}
                  </div>
                </div>
              );
            })}
          </CardContent>
        </Card>
      )}

      <section aria-labelledby="active-people-heading" className="space-y-3">
        <div className="flex flex-wrap items-baseline justify-between gap-2 px-1">
          <h3 id="active-people-heading" className="text-sm font-semibold text-foreground">
            Active in the last 30 days
          </h3>
          <span className="text-xs text-muted-foreground">
            {plural(people.active_people.length, "contributor")} · sorted by most recent activity
          </span>
        </div>

        {people.active_people.length === 0 ? (
          <Card className="border-dashed">
            <CardContent className="py-8 text-center text-sm text-muted-foreground">
              No contributors recorded commits or pull requests in the last 30 days.
            </CardContent>
          </Card>
        ) : (
          <div className="space-y-3">
            {people.active_people.map((person) => (
              <PersonContributionCard
                key={person.id}
                person={person}
                isExpanded={Boolean(expandedPeople[person.id])}
                isHighlighted={highlightedPersonId === person.id}
                onToggleCommits={() => togglePersonCommits(person.id)}
              />
            ))}
          </div>
        )}
      </section>

      {people.earlier_people.length > 0 && (
        <section aria-labelledby="earlier-people-heading" className="space-y-3">
          <div className="flex flex-wrap items-baseline justify-between gap-2 px-1">
            <h3 id="earlier-people-heading" className="text-sm font-semibold text-foreground">
              Earlier contributors
            </h3>
            <span className="text-xs text-muted-foreground">
              {plural(people.earlier_people.length, "contributor")} · active over 30 days ago
            </span>
          </div>

          <div className="space-y-3">
            {people.earlier_people.map((person) => (
              <PersonContributionCard
                key={person.id}
                person={person}
                isExpanded={Boolean(expandedPeople[person.id])}
                isHighlighted={highlightedPersonId === person.id}
                onToggleCommits={() => togglePersonCommits(person.id)}
              />
            ))}
          </div>
        </section>
      )}
    </div>
  );
}

function ProjectHealthView({ health }: { health: ProjectHealthResponse }) {
  const prefersReducedMotion = useReducedMotion();
  const [expandedCards, setExpandedCards] = useState<Record<string, boolean>>({});
  const [evidenceLimits, setEvidenceLimits] = useState<Record<string, number>>({});

  useEffect(() => {
    setExpandedCards({});
    setEvidenceLimits({});
  }, [health.project_id]);

  const toggleEvidence = (cardId: string) => {
    setExpandedCards((prev) => ({ ...prev, [cardId]: !prev[cardId] }));
  };

  const loadMoreEvidence = (cardId: string, total: number) => {
    setEvidenceLimits((prev) => ({
      ...prev,
      [cardId]: Math.min(total, (prev[cardId] ?? 15) + 15),
    }));
  };

  const statusConfig = {
    needs_attention: {
      icon: AlertTriangle,
      colorVar: "var(--theme-amber)",
      softBgVar: "var(--theme-amber-soft)",
    },
    unknown: {
      icon: HelpCircle,
      colorVar: "var(--theme-neutral)",
      softBgVar: "var(--theme-neutral-soft)",
    },
    good: {
      icon: CheckCircle2,
      colorVar: "var(--theme-forest)",
      softBgVar: "var(--theme-forest-soft)",
    },
  } as const;

  return (
    <div className="space-y-6">
      <Card>
        <CardContent className="p-6 sm:p-7 flex flex-col lg:flex-row lg:items-center justify-between gap-4">
          <div className="space-y-2 max-w-3xl">
            <div className="flex flex-wrap items-center gap-2.5 text-xs">
              <span className="inline-flex items-center gap-1.5 font-semibold uppercase tracking-wider text-primary">
                <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Repository hygiene</span>
              </span>
              {health.github_repo && (
                <>
                  <span className="text-muted-foreground/50" aria-hidden="true">·</span>
                  <span className="font-mono text-muted-foreground">
                    {health.github_repo}
                    {health.default_branch ? ` (${health.default_branch})` : ""}
                  </span>
                </>
              )}
            </div>
            <p className="text-base sm:text-lg font-medium text-foreground leading-relaxed">
              {health.summary}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2 shrink-0">
            {health.counts.needs_attention > 0 && (
              <span
                className="inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-semibold"
                style={{
                  backgroundColor: "var(--theme-amber-soft)",
                  color: "var(--theme-amber)",
                }}
              >
                <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{health.counts.needs_attention} need attention</span>
              </span>
            )}
            {health.counts.unknown > 0 && (
              <span
                className="inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-semibold"
                style={{
                  backgroundColor: "var(--theme-neutral-soft)",
                  color: "var(--theme-neutral)",
                }}
              >
                <HelpCircle className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{health.counts.unknown} unknown</span>
              </span>
            )}
            {health.counts.good > 0 && (
              <span
                className="inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-semibold"
                style={{
                  backgroundColor: "var(--theme-forest-soft)",
                  color: "var(--theme-forest)",
                }}
              >
                <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{health.counts.good} good</span>
              </span>
            )}
          </div>
        </CardContent>
      </Card>

      <div className="space-y-4">
        {health.cards.map((card, idx) => {
          const cfg = statusConfig[card.status];
          const StatusIcon = cfg.icon;
          const isExpanded = Boolean(expandedCards[card.id]);
          const panelId = `health-evidence-${card.id}`;

          return (
            <motion.div
              key={card.id}
              initial={prefersReducedMotion ? false : { opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              transition={
                prefersReducedMotion
                  ? { duration: 0 }
                  : { duration: 0.2, delay: Math.min(idx * 0.04, 0.16), ease: "easeOut" }
              }
            >
              <Card>
                <CardContent className="p-5 sm:p-6 space-y-3">
                  <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-2.5">
                    <div className="space-y-1 min-w-0">
                      <div className="flex flex-wrap items-center gap-2.5">
                        <h3 className="text-base font-semibold text-foreground">{card.title}</h3>
                        <span
                          className="inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-semibold"
                          style={{
                            backgroundColor: cfg.softBgVar,
                            color: cfg.colorVar,
                          }}
                        >
                          <StatusIcon className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>{card.status_label}</span>
                        </span>
                      </div>
                      <p className="text-sm font-medium text-foreground/90">
                        {card.metric_summary}
                      </p>
                      <p className="text-xs sm:text-sm text-muted-foreground">
                        {card.why_it_matters}
                      </p>
                    </div>
                  </div>

                  <div className="rounded-xl bg-secondary/45 px-3.5 py-2.5 text-xs text-foreground flex items-start gap-2">
                    <Lightbulb className="h-3.5 w-3.5 text-primary shrink-0 mt-0.5" aria-hidden="true" />
                    <span>
                      <strong className="font-semibold">Suggested fix:</strong> {card.suggested_fix}
                    </span>
                  </div>

                  {card.evidence.length > 0 && (
                    <div className="pt-1">
                      <button
                        type="button"
                        aria-expanded={isExpanded}
                        aria-controls={panelId}
                        onClick={() => toggleEvidence(card.id)}
                        className="inline-flex min-h-[32px] items-center gap-1.5 rounded-md px-2 text-xs font-medium text-primary hover:bg-primary/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                      >
                        {isExpanded ? (
                          <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                        ) : (
                          <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                        )}
                        <span>
                          {isExpanded
                            ? `Hide evidence (${card.evidence.length})`
                            : `Show evidence (${card.evidence.length})`}
                        </span>
                      </button>

                      <AnimatePresence initial={false}>
                        {isExpanded && (() => {
                          const visibleLimit = evidenceLimits[card.id] ?? 15;
                          const visibleEvidence = card.evidence.slice(0, visibleLimit);
                          const hasMore = visibleEvidence.length < card.evidence.length;
                          return (
                            <motion.div
                              id={panelId}
                              initial={prefersReducedMotion ? false : { opacity: 0, height: 0 }}
                              animate={{ opacity: 1, height: "auto" }}
                              exit={prefersReducedMotion ? undefined : { opacity: 0, height: 0 }}
                              transition={
                                prefersReducedMotion ? { duration: 0 } : { duration: 0.2, ease: "easeOut" }
                              }
                              className="overflow-hidden"
                            >
                              <div className="mt-2.5 space-y-2 border-t border-border/60 pt-2.5">
                                {card.evidence.length > 15 && (
                                  <div className="text-[11px] font-medium text-muted-foreground">
                                    Showing {visibleEvidence.length} of {card.evidence.length}
                                  </div>
                                )}
                                {visibleEvidence.map((ev, evIdx) => (
                                  <div
                                    key={`${card.id}-ev-${evIdx}`}
                                    className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border/70 bg-background/80 px-3.5 py-2 text-xs"
                                  >
                                    <div className="min-w-0 space-y-0.5">
                                      <div className="font-medium text-foreground break-words">
                                        {ev.label}
                                      </div>
                                      <div className="text-[11px] text-muted-foreground flex flex-wrap items-center gap-2">
                                        <span>{ev.detail}</span>
                                        {ev.date && (
                                          <>
                                            <span aria-hidden="true">·</span>
                                            <span>{ev.date}</span>
                                          </>
                                        )}
                                      </div>
                                    </div>
                                    {ev.url && (
                                      <a
                                        href={ev.url}
                                        target="_blank"
                                        rel="noopener noreferrer"
                                        className="inline-flex min-h-[28px] items-center gap-1 rounded-lg border border-border/80 bg-card px-2.5 py-0.5 font-mono text-[11px] text-primary hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring shrink-0"
                                      >
                                        <span>View on GitHub</span>
                                        <ExternalLink className="h-2.5 w-2.5" aria-hidden="true" />
                                      </a>
                                    )}
                                  </div>
                                ))}

                                {hasMore && (
                                  <div className="pt-1 flex items-center justify-between gap-2">
                                    <span className="text-[11px] text-muted-foreground">
                                      Showing {visibleEvidence.length} of {card.evidence.length}
                                    </span>
                                    <Button
                                      size="sm"
                                      variant="outline"
                                      onClick={() => loadMoreEvidence(card.id, card.evidence.length)}
                                    >
                                      Load more
                                    </Button>
                                  </div>
                                )}
                              </div>
                            </motion.div>
                          );
                        })()}
                      </AnimatePresence>
                    </div>
                  )}
                </CardContent>
              </Card>
            </motion.div>
          );
        })}
      </div>
    </div>
  );
}

function ProjectNextStepsView({
  workspace,
  nextSteps,
  onOpenTab,
}: {
  workspace: string;
  nextSteps: ProjectNextStepsResponse;
  onOpenTab: (tab: InsightTab) => void;
}) {
  const queryClient = useQueryClient();
  const prefersReducedMotion = useReducedMotion();
  const [busyId, setBusyId] = useState<string | null>(null);
  const [decisionError, setDecisionError] = useState<string | null>(null);

  useEffect(() => {
    setDecisionError(null);
  }, [nextSteps.project_id]);

  const handleDecision = async (
    suggestionId: string,
    action: "done" | "dismiss" | "undo"
  ) => {
    setBusyId(suggestionId);
    setDecisionError(null);
    try {
      await graphApi.resolveNextStep(workspace, nextSteps.project_id, {
        suggestion_id: suggestionId,
        action,
      });
      await queryClient.invalidateQueries({
        queryKey: ["graph-next-steps", workspace, nextSteps.project_id],
      });
      await queryClient.refetchQueries({
        queryKey: ["graph-next-steps", workspace, nextSteps.project_id],
      });
    } catch {
      setDecisionError("Could not update that suggestion right now. Please try again.");
    } finally {
      setBusyId(null);
    }
  };

  const priorityTokens = {
    High: { colorVar: "var(--theme-crimson)", softBgVar: "var(--theme-crimson-soft)" },
    Medium: { colorVar: "var(--theme-amber)", softBgVar: "var(--theme-amber-soft)" },
    Low: { colorVar: "var(--theme-cobalt)", softBgVar: "var(--theme-cobalt-soft)" },
  } as const;

  const activeSuggestions = nextSteps.suggestions.filter((s) => s.user_status === "active");
  const resolvedSuggestions = nextSteps.suggestions.filter((s) => s.user_status !== "active");

  return (
    <div className="space-y-6">
      {decisionError && <Alert variant="error">{decisionError}</Alert>}
      <Card>
        <CardContent className="p-6 sm:p-7 flex flex-col lg:flex-row lg:items-center justify-between gap-4">
          <div className="space-y-2 max-w-3xl">
            <div className="flex flex-wrap items-center gap-2.5 text-xs">
              <span className="inline-flex items-center gap-1.5 font-semibold uppercase tracking-wider text-primary">
                <Lightbulb className="h-3.5 w-3.5" aria-hidden="true" />
                <span>What should we do next?</span>
              </span>
              {nextSteps.github_repo && (
                <>
                  <span className="text-muted-foreground/50" aria-hidden="true">·</span>
                  <span className="font-mono text-muted-foreground">{nextSteps.github_repo}</span>
                </>
              )}
            </div>
            <p className="text-base sm:text-lg font-medium text-foreground leading-relaxed">
              {nextSteps.summary}
            </p>
            <p className="text-xs text-muted-foreground">
              Suggestions are rule-based from synced GitHub Health, People, Timeline, PR, and Issue data. Marking Done saves your note and rechecks after the next sync.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2 shrink-0 text-xs">
            <span className="rounded-full bg-secondary px-3 py-1 font-medium text-foreground">
              {activeSuggestions.length} active
            </span>
            {nextSteps.counts.done > 0 && (
              <span
                className="rounded-full px-3 py-1 font-medium"
                style={{
                  backgroundColor: "var(--theme-forest-soft)",
                  color: "var(--theme-forest)",
                }}
              >
                {nextSteps.counts.done} done (unverified)
              </span>
            )}
            {nextSteps.counts.dismissed > 0 && (
              <span className="rounded-full bg-secondary px-3 py-1 font-medium text-muted-foreground">
                {nextSteps.counts.dismissed} dismissed
              </span>
            )}
          </div>
        </CardContent>
      </Card>

      {nextSteps.suggestions.length === 0 ? (
        <Card className="border-dashed">
          <CardContent className="py-16 px-6 text-center max-w-lg mx-auto space-y-3">
            <CheckCircle2 className="h-8 w-8 mx-auto text-[#166534] dark:text-[#6ee7a0]" />
            <h3 className="text-lg font-semibold text-foreground">
              No urgent follow-up steps right now
            </h3>
            <p className="text-sm text-muted-foreground">
              Current GitHub Health, People, Timeline, PR, and Issue evidence shows no clear blockers or missing steps.
            </p>
          </CardContent>
        </Card>
      ) : (
        <>
          {activeSuggestions.length > 0 && (
            <div className="space-y-4">
              {activeSuggestions.map((item, idx) => {
                const pStyle = priorityTokens[item.priority];
                const isBusy = busyId === item.id;
                return (
                  <motion.div
                    key={item.id}
                    initial={prefersReducedMotion ? false : { opacity: 0, y: 6 }}
                    animate={{ opacity: 1, y: 0 }}
                    transition={
                      prefersReducedMotion
                        ? { duration: 0 }
                        : { duration: 0.2, delay: Math.min(idx * 0.04, 0.16), ease: "easeOut" }
                    }
                  >
                    <Card>
                      <CardContent className="p-5 sm:p-6 space-y-3.5">
                        <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-3">
                          <div className="space-y-1.5 min-w-0">
                            <div className="flex flex-wrap items-center gap-2">
                              <span
                                className="inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-semibold"
                                style={{
                                  backgroundColor: pStyle.softBgVar,
                                  color: pStyle.colorVar,
                                }}
                              >
                                {item.priority} priority
                              </span>
                              <span className="rounded-full bg-secondary px-2.5 py-0.5 text-xs font-medium text-muted-foreground">
                                {item.effort_label}
                              </span>
                            </div>
                            <h3 className="text-base font-semibold text-foreground">
                              {item.action}
                            </h3>
                            <p className="text-sm text-muted-foreground">{item.why_it_matters}</p>
                          </div>

                          <div className="flex items-center gap-2 shrink-0">
                            <Button
                              size="sm"
                              disabled={isBusy}
                              onClick={() => void handleDecision(item.id, "done")}
                            >
                              Done
                            </Button>
                            <Button
                              size="sm"
                              variant="outline"
                              disabled={isBusy}
                              onClick={() => void handleDecision(item.id, "dismiss")}
                            >
                              Dismiss
                            </Button>
                          </div>
                        </div>

                        <div className="rounded-xl bg-secondary/45 px-3.5 py-2.5 text-xs text-foreground">
                          <strong className="font-semibold">Why this priority:</strong>{" "}
                          {item.priority_reason}
                        </div>

                        {item.evidence_links.length > 0 && (
                          <div className="flex flex-wrap items-center gap-2 pt-0.5">
                            <span className="text-xs font-medium text-muted-foreground">
                              Evidence:
                            </span>
                            {item.evidence_links.map((ev, evIdx) =>
                              ev.view ? (
                                <button
                                  key={`${item.id}-ev-${evIdx}`}
                                  type="button"
                                  onClick={() => onOpenTab(ev.view!)}
                                  className="inline-flex min-h-[28px] items-center gap-1 rounded-lg border border-border/80 bg-card px-2.5 py-0.5 text-xs font-medium text-primary hover:bg-primary/5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                                >
                                  <span>{ev.label}</span>
                                  <ArrowRight className="h-3 w-3" aria-hidden="true" />
                                </button>
                              ) : ev.url ? (
                                <a
                                  key={`${item.id}-ev-${evIdx}`}
                                  href={ev.url}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="inline-flex min-h-[28px] items-center gap-1 rounded-lg border border-border/80 bg-card px-2.5 py-0.5 text-xs text-primary hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                                >
                                  <span>{ev.label}</span>
                                  <ExternalLink className="h-3 w-3" aria-hidden="true" />
                                </a>
                              ) : null
                            )}
                          </div>
                        )}
                      </CardContent>
                    </Card>
                  </motion.div>
                );
              })}
            </div>
          )}

          {resolvedSuggestions.length > 0 && (
            <section aria-labelledby="resolved-next-steps-heading" className="space-y-3">
              <h3
                id="resolved-next-steps-heading"
                className="text-xs font-semibold uppercase tracking-wider text-muted-foreground px-1"
              >
                Done or dismissed
              </h3>
              <div className="space-y-2.5">
                {resolvedSuggestions.map((item) => {
                  const isBusy = busyId === item.id;
                  const isDone = item.user_status === "done";
                  return (
                    <Card key={item.id} className="border-dashed bg-secondary/20">
                      <CardContent className="p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                        <div className="min-w-0 space-y-1">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="text-sm font-medium text-foreground">
                              {item.action}
                            </span>
                            <span
                              className="rounded-full px-2 py-0.5 text-[11px] font-medium"
                              style={
                                isDone
                                  ? {
                                      backgroundColor: item.needs_recheck
                                        ? "var(--theme-amber-soft)"
                                        : "var(--theme-forest-soft)",
                                      color: item.needs_recheck
                                        ? "var(--theme-amber)"
                                        : "var(--theme-forest)",
                                    }
                                  : undefined
                              }
                            >
                              {isDone
                                ? item.needs_recheck
                                  ? "Needs recheck after sync"
                                  : "Done (unverified)"
                                : "Dismissed"}
                            </span>
                          </div>
                          {item.verification_note && (
                            <p className="text-xs text-muted-foreground">
                              {item.verification_note}
                            </p>
                          )}
                        </div>
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={isBusy}
                          onClick={() => void handleDecision(item.id, "undo")}
                          className="shrink-0"
                        >
                          Undo
                        </Button>
                      </CardContent>
                    </Card>
                  );
                })}
              </div>
            </section>
          )}
        </>
      )}
    </div>
  );
}

function PlannedViewCard({
  tab,
  onBackToOverview,
}: {
  tab: InsightTab;
  onBackToOverview: () => void;
}) {
  const details: Record<
    Exclude<InsightTab, "overview" | "graph">,
    { title: string; summary: string; dataNeeded: string }
  > = {
    timeline: {
      title: "Timeline (Planned next)",
      summary: "Groups commits over time into plain-English features or themes.",
      dataNeeded:
        "Needs deterministic/AI commit theme grouping over synced commit messages and changed file folders.",
    },
    people: {
      title: "People (Planned next)",
      summary: "Shows what each contributor worked on and when they were last active — without ranking.",
      dataNeeded:
        "Needs GitHub login normalization so Git commit emails and PR authors merge into one person record.",
    },
    health: {
      title: "GitHub Health (Planned next)",
      summary:
        "Tracks direct commits to main vs. PRs, unreviewed merges, stale branches, branch protection, and vague commit messages.",
      dataNeeded:
        "Needs PR commit SHA tracking, branch listing from GitHub API, and branch protection status checks.",
    },
    next: {
      title: "Next Steps (Planned next)",
      summary: "Lists up to 5 concrete suggested actions, each backed by repository evidence.",
      dataNeeded:
        "Builds on Overview + GitHub Health signals to generate evidence-backed suggestions.",
    },
  };

  const info = details[tab as Exclude<InsightTab, "overview" | "graph">];

  return (
    <Card className="border-dashed">
      <CardContent className="py-16 px-6 text-center max-w-lg mx-auto space-y-3">
        <span className="inline-flex rounded-full bg-secondary px-3 py-1 font-mono text-[11px] font-semibold text-muted-foreground">
          COMING IN NEXT STEP
        </span>
        <h3 className="text-lg font-semibold text-foreground">{info.title}</h3>
        <p className="text-sm text-muted-foreground leading-relaxed">{info.summary}</p>
        <p className="text-xs text-muted-foreground bg-secondary/40 rounded-lg p-3 border border-border/60">
          {info.dataNeeded}
        </p>
        <div className="pt-2">
          <Button variant="outline" size="sm" onClick={onBackToOverview}>
            Back to Overview
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}
