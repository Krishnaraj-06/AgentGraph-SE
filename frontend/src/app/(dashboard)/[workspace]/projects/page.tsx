"use client";

import { useState, useEffect, useMemo, useRef, use } from "react";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { motion, AnimatePresence } from "framer-motion";
import {
  FolderKanban,
  Plus,
  Github,
  RefreshCw,
  GitCommit,
  CircleDot,
  GitPullRequest,
  CheckCircle2,
  Clock,
  X,
  Network,
  Trash2,
  Search,
  MessageSquareCode,
  ExternalLink,
  Layers,
} from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Alert } from "@/components/ui/alert";
import { Skeleton } from "@/components/ui/skeleton";
import { projectsApi } from "@/lib/projects-api";
import { githubApi, type SyncJobStatus, type SyncStatus } from "@/lib/github-api";
import { graphApi, type GraphBuildStatus } from "@/lib/graph-api";
import { copilotApi } from "@/lib/copilot-api";
import { formatRelativeTime, cn } from "@/lib/utils";
import {
  jiraApi,
  type JiraIssueItem,
  type JiraStatus,
} from "@/lib/jira-api";
import type { Project } from "@/types";
import { useAuthStore } from "@/lib/store";

interface Props {
  params: Promise<{ workspace: string }>;
}

type FilterMode = "all" | "graph_ready" | "synced" | "needs_setup";

function formatRepoLabel(repo: string | null) {
  if (!repo) return null;
  return repo.replace(/^https?:\/\/(www\.)?github\.com\//i, "").replace(/\.git$/i, "");
}

function isErrorMessage(msg: string) {
  const lower = msg.toLowerCase();
  return [
    "failed",
    "rate limit",
    "exceeded",
    "error",
    "could not",
    "lost connection",
    "not found",
    "permission",
    "rejected",
    "must match",
    "required",
  ].some((word) => lower.includes(word));
}

function formatSyncMessage(msg: string) {
  return msg.replace(/Resets at (\d{9,11})\.?/i, (_match, rawTs: string) => {
    const epochMs = Number(rawTs) * 1000;
    if (!Number.isFinite(epochMs)) return `Resets at ${rawTs}.`;
    const timeLabel = new Date(epochMs).toLocaleTimeString([], {
      hour: "2-digit",
      minute: "2-digit",
    });
    return `Resets at ${timeLabel}.`;
  });
}

const PUBLIC_JIRA_SITE_OPTIONS = [
  { label: "Apache Public Jira (No Account)", url: "https://issues.apache.org/jira" },
  { label: "Atlassian Public Jira", url: "https://jira.atlassian.com" },
  { label: "MongoDB Public Jira", url: "https://jira.mongodb.org" },
  { label: "Red Hat Public Jira", url: "https://issues.redhat.com" },
];

export default function ProjectsPage({ params }: Props) {
  const { workspace } = use(params);
  const queryClient = useQueryClient();
  const [showCreate, setShowCreate] = useState(false);
  const [newName, setNewName] = useState("");
  const [newRepo, setNewRepo] = useState("");
  const [newJiraKey, setNewJiraKey] = useState("");
  const [newJiraSiteUrl, setNewJiraSiteUrl] = useState("");
  const [creating, setCreating] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [filterMode, setFilterMode] = useState<FilterMode>("all");

  const [syncStatuses, setSyncStatuses] = useState<Record<string, SyncStatus>>({});
  const [syncJobStatuses, setSyncJobStatuses] = useState<Record<string, SyncJobStatus>>({});
  const [syncing, setSyncing] = useState<string | null>(null);
  const [syncResult, setSyncResult] = useState<{ id: string; msg: string } | null>(null);
  const [buildingGraph, setBuildingGraph] = useState<string | null>(null);
  const [graphResult, setGraphResult] = useState<{ id: string; msg: string } | null>(null);
  const [graphBuildStatuses, setGraphBuildStatuses] = useState<Record<string, GraphBuildStatus>>({});
  const [deletingId, setDeletingId] = useState<string | null>(null);

  const {
    data: projects = [],
    isLoading: projectsLoading,
    error: projectsErr,
  } = useQuery({
    queryKey: ["projects", workspace],
    queryFn: () => projectsApi.list(workspace),
  });

  const { data: contexts = [] } = useQuery({
    queryKey: ["copilot-context", workspace],
    queryFn: () => copilotApi.getContext(workspace).catch(() => []),
  });

  const { data: ghStatus } = useQuery({
    queryKey: ["github-status", workspace],
    queryFn: () => githubApi.status(workspace),
  });

  const { data: jiraStatus = { connected: false } as JiraStatus } = useQuery({
    queryKey: ["jira-status", workspace],
    queryFn: () => jiraApi.status(workspace),
  });

  const { data: publicPresets = [] } = useQuery({
    queryKey: ["github-public-presets", workspace],
    queryFn: () => githubApi.publicPresets(workspace).catch(() => []),
  });

  const contextByProject = useMemo(() => {
    const map: Record<string, (typeof contexts)[number]> = {};
    for (const ctx of contexts) {
      map[ctx.project_id] = ctx;
    }
    return map;
  }, [contexts]);

  const ghConnected = !!ghStatus?.connected;
  const loading = projectsLoading && projects.length === 0;
  const error =
    actionError ??
    (projectsErr
      ? "Could not load this workspace's projects. Please refresh and try again."
      : null);
  const setError = setActionError;

  const pollGraphBuild = async (
    projectId: string,
    jobId: string,
    shouldContinue: () => boolean = () => true
  ) => {
    while (shouldContinue()) {
      await new Promise((resolve) => setTimeout(resolve, 1500));
      if (!shouldContinue()) return;
      let current: GraphBuildStatus;
      try {
        current = await graphApi.buildStatus(workspace, jobId);
      } catch {
        setGraphResult({
          id: projectId,
          msg: "Could not check graph build progress. Refresh to check its status.",
        });
        return;
      }
      setGraphBuildStatuses((previous) => ({ ...previous, [projectId]: current }));
      if (current.status === "completed") {
        const stats = current.stats;
        setGraphResult({
          id: projectId,
          msg: `✓ Graph built — ${stats?.developers ?? 0} developers, ${stats?.commits ?? 0} commits, ${stats?.issues ?? 0} issues, ${stats?.relationships ?? 0} relationships`,
        });
        void queryClient.invalidateQueries({ queryKey: ["graph", workspace, projectId] });
        void queryClient.invalidateQueries({ queryKey: ["copilot-context", workspace] });
        void queryClient.invalidateQueries({ queryKey: ["overview", workspace] });
        return;
      }
      if (current.status === "failed") {
        setGraphResult({
          id: projectId,
          msg: current.error ?? "Graph build failed. Check the backend logs for details.",
        });
        return;
      }
    }
  };

  const pollSyncJob = async (
    projectId: string,
    jobId: string,
    shouldContinue: () => boolean = () => true
  ) => {
    while (shouldContinue()) {
      await new Promise((resolve) => setTimeout(resolve, 1200));
      if (!shouldContinue()) return;
      let current: SyncJobStatus;
      try {
        current = await githubApi.syncJobStatus(workspace, jobId);
      } catch {
        setSyncResult({
          id: projectId,
          msg: "Lost connection while polling sync progress. Refresh to check status.",
        });
        return;
      }
      setSyncJobStatuses((previous) => ({ ...previous, [projectId]: current }));
      if (current.status === "completed") {
        const s = current.summary ?? {};
        const modeTag = current.sync_mode === "public_anonymous" ? " (public API)" : "";
        const graphNote = current.auto_build_graph ? " & built graph" : "";
        const jiraNote =
          typeof s.jira_issues_ingested === "number" && s.jira_issues_ingested > 0
            ? `, ${s.jira_issues_ingested} Jira`
            : "";
        setSyncResult({
          id: projectId,
          msg: `✓ Synced${modeTag}${graphNote} — ${s.commits ?? 0} commits, ${s.pull_requests ?? 0} PRs, ${s.issues ?? 0} issues${jiraNote}.`,
        });
        const [, status] = await Promise.all([
          queryClient.invalidateQueries({ queryKey: ["projects", workspace] }),
          githubApi.syncStatus(workspace, projectId),
        ]);
        setSyncStatuses((prev) => ({ ...prev, [projectId]: status }));
        void queryClient.invalidateQueries({ queryKey: ["jira-status", workspace] });
        void queryClient.invalidateQueries({ queryKey: ["jira-issues", workspace, projectId] });
        void queryClient.invalidateQueries({ queryKey: ["graph", workspace, projectId] });
        void queryClient.invalidateQueries({ queryKey: ["overview", workspace] });
        void queryClient.invalidateQueries({ queryKey: ["copilot-context", workspace] });
        return;
      }
      if (current.status === "failed") {
        setSyncResult({
          id: projectId,
          msg: current.error ?? "Sync failed. Check repository access and try again.",
        });
        return;
      }
    }
  };

  useEffect(() => {
    if (projects.length === 0) return;
    let active = true;
    const restoreRunningJobs = async () => {
      await Promise.all(
        projects.map(async (project) => {
          try {
            const sJob = await githubApi.latestSyncJobStatus(workspace, project.id);
            if (active && sJob) {
              setSyncJobStatuses((prev) => ({ ...prev, [project.id]: sJob }));
              if (sJob.status === "running" || sJob.status === "queued") {
                setSyncing(project.id);
                await pollSyncJob(project.id, sJob.job_id, () => active);
                if (active) setSyncing((curr) => (curr === project.id ? null : curr));
              }
            }
          } catch {
            /* ignore if offline */
          }
          let status: GraphBuildStatus | null;
          try {
            status = await graphApi.latestBuildStatus(workspace, project.id);
          } catch {
            return;
          }
          if (!active || !status) return;
          setGraphBuildStatuses((previous) => ({ ...previous, [project.id]: status }));
          if (status.status === "running" || status.status === "queued") {
            await pollGraphBuild(project.id, status.job_id, () => active);
          } else if (status.status === "failed") {
            setGraphResult({ id: project.id, msg: status.error ?? "Graph build failed." });
          }
        })
      );
    };
    void restoreRunningJobs();
    return () => {
      active = false;
    };
  }, [projects, workspace]);

  useEffect(() => {
    projects.forEach((p) => {
      githubApi.syncStatus(workspace, p.id).then((s) => {
        setSyncStatuses((prev) => ({ ...prev, [p.id]: s }));
      });
    });
  }, [projects, workspace]);

  const handleCreate = async () => {
    if (!newName.trim()) return;
    setCreating(true);
    setError(null);
    try {
      const cleanedRepo = newRepo.trim()
        ? formatRepoLabel(newRepo.trim()) ?? undefined
        : undefined;
      const cleanedJiraKey = newJiraKey.trim()
        ? newJiraKey.trim().toUpperCase()
        : undefined;
      const cleanedJiraSite = newJiraSiteUrl.trim() || undefined;
      const project = await projectsApi.create(workspace, {
        name: newName.trim(),
        ...(cleanedRepo ? { github_repo_full_name: cleanedRepo } : {}),
        ...(cleanedJiraKey ? { jira_project_key: cleanedJiraKey } : {}),
      });
      if (cleanedJiraKey && cleanedJiraSite) {
        await jiraApi
          .linkProject(workspace, project.id, cleanedJiraKey, cleanedJiraSite)
          .catch(() => null);
        void queryClient.invalidateQueries({ queryKey: ["jira-status", workspace] });
      }
      queryClient.setQueryData<Project[]>(["projects", workspace], (prev = []) => [...prev, project]);
      void queryClient.invalidateQueries({ queryKey: ["overview", workspace] });
      void queryClient.invalidateQueries({ queryKey: ["copilot-context", workspace] });
      setNewName("");
      setNewRepo("");
      setNewJiraKey("");
      setNewJiraSiteUrl("");
      setShowCreate(false);
    } catch (err: unknown) {
      const msg = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      setError(typeof msg === "string" ? msg : "Failed to create project.");
    } finally {
      setCreating(false);
    }
  };

  const handleDelete = async (projectId: string) => {
    setDeletingId(projectId);
    setError(null);
    try {
      await projectsApi.delete(workspace, projectId);
      queryClient.setQueryData<Project[]>(["projects", workspace], (prev = []) =>
        prev.filter((p) => p.id !== projectId)
      );
      if (useAuthStore.getState().selectedProjectId === projectId) {
        useAuthStore.getState().setSelectedProjectId(null);
      }
      void queryClient.invalidateQueries({ queryKey: ["overview", workspace] });
      void queryClient.invalidateQueries({ queryKey: ["copilot-context", workspace] });
      void queryClient.removeQueries({ queryKey: ["graph", workspace, projectId] });
    } catch (err: unknown) {
      const msg = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      setError(typeof msg === "string" ? msg : "Could not delete this project.");
    } finally {
      setDeletingId(null);
    }
  };

  const handleLinkRepo = async (projectId: string, repoFullName: string) => {
    const cleanedRepo = formatRepoLabel(repoFullName.trim()) ?? repoFullName.trim();
    await githubApi.linkRepo(workspace, projectId, cleanedRepo);
    await queryClient.invalidateQueries({ queryKey: ["projects", workspace] });
    void queryClient.invalidateQueries({ queryKey: ["copilot-context", workspace] });
  };

  const handleSync = async (projectId: string) => {
    setSyncing(projectId);
    setSyncResult(null);
    setGraphResult(null);
    try {
      const started = await githubApi.startSync(workspace, projectId, true);
      setSyncJobStatuses((previous) => ({ ...previous, [projectId]: started }));
      await pollSyncJob(projectId, started.job_id);
    } catch (err: unknown) {
      const msg = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      setSyncResult({
        id: projectId,
        msg: typeof msg === "string" ? msg : "Sync failed. Please try again.",
      });
    } finally {
      setSyncing(null);
    }
  };

  const handleBuildGraph = async (projectId: string) => {
    useAuthStore.getState().setSelectedProjectId(projectId);
    setBuildingGraph(projectId);
    setGraphResult(null);
    try {
      const result = await graphApi.buildGraph(workspace, projectId);
      setGraphBuildStatuses((previous) => ({
        ...previous,
        [projectId]: {
          ...result,
          error: null,
          stats: null,
        },
      }));
      await pollGraphBuild(projectId, result.job_id);
    } catch (err: unknown) {
      const msg = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      const timeout = (err as { code?: string })?.code === "ECONNABORTED";
      setGraphResult({
        id: projectId,
        msg:
          typeof msg === "string"
            ? msg
            : timeout
            ? "Graph build is taking longer than expected. Wait before retrying."
            : "Graph build failed.",
      });
    } finally {
      setBuildingGraph(null);
    }
  };

  const enrichedProjects = useMemo(() => {
    return projects.map((p) => {
      const ctx = contextByProject[p.id];
      const sync = syncStatuses[p.id];
      const syncJob = syncJobStatuses[p.id];
      const buildStatus = graphBuildStatuses[p.id];
      const commitCount = sync?.commit_count ?? ctx?.total_commits ?? 0;
      const prCount = sync?.pr_count ?? ctx?.total_pull_requests ?? 0;
      const issueCount = sync?.issue_count ?? ctx?.total_issues ?? 0;
      const graphBuilt =
        Boolean(ctx?.graph_available) ||
        buildStatus?.status === "completed" ||
        Boolean(syncJob?.status === "completed" && syncJob?.auto_build_graph);
      const graphNodes = ctx?.graph_nodes_count ?? 0;
      const isSynced = Boolean(p.synced_at || sync?.synced_at || commitCount > 0);
      return {
        project: p,
        ctx,
        sync,
        syncJob,
        buildStatus,
        commitCount,
        prCount,
        issueCount,
        graphBuilt,
        graphNodes,
        isSynced,
      };
    });
  }, [projects, contextByProject, syncStatuses, syncJobStatuses, graphBuildStatuses]);

  const counts = useMemo(() => {
    return {
      all: enrichedProjects.length,
      graphReady: enrichedProjects.filter((e) => e.graphBuilt).length,
      synced: enrichedProjects.filter((e) => e.isSynced).length,
      needsSetup: enrichedProjects.filter((e) => !e.isSynced && !e.graphBuilt).length,
    };
  }, [enrichedProjects]);

  const duplicateRepoGroups = useMemo(() => {
    const groups: Record<string, string[]> = {};
    for (const item of enrichedProjects) {
      const repo = formatRepoLabel(item.project.github_repo_full_name)?.toLowerCase();
      if (!repo) continue;
      if (!groups[repo]) groups[repo] = [];
      groups[repo].push(item.project.name);
    }
    return Object.entries(groups)
      .filter(([, names]) => names.length > 1)
      .map(([repo, names]) => ({ repo, names }));
  }, [enrichedProjects]);

  const filteredProjects = useMemo(() => {
    const q = search.trim().toLowerCase();
    return enrichedProjects.filter((item) => {
      if (filterMode === "graph_ready" && !item.graphBuilt) return false;
      if (filterMode === "synced" && !item.isSynced) return false;
      if (filterMode === "needs_setup" && (item.isSynced || item.graphBuilt)) return false;
      if (!q) return true;
      return (
        item.project.name.toLowerCase().includes(q) ||
        (item.project.github_repo_full_name ?? "").toLowerCase().includes(q) ||
        (item.project.jira_project_key ?? "").toLowerCase().includes(q)
      );
    });
  }, [enrichedProjects, filterMode, search]);

  return (
    <div className="space-y-4 animate-fade-in">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <p className="text-xs text-muted-foreground">
            Organize repositories, remove duplicates, sync commits/README, and build Neo4j knowledge graphs.
          </p>
        </div>
        <Button onClick={() => setShowCreate(true)} size="sm" className="gap-2 self-start sm:self-auto h-8 text-xs">
          <Plus className="h-3.5 w-3.5" />
          New Project
        </Button>
      </div>

      {projects.length > 0 && (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
          <div className="rounded-xl border border-border bg-card p-3" style={{ borderLeftWidth: "3px", borderLeftColor: "var(--theme-cobalt)" }}>
            <span className="text-[11px] font-medium text-muted-foreground">Repositories</span>
            <div className="text-xl font-bold tabular-nums text-foreground mt-0.5">{counts.all}</div>
          </div>
          <div className="rounded-xl border border-border bg-card p-3" style={{ borderLeftWidth: "3px", borderLeftColor: "var(--theme-indigo)" }}>
            <span className="text-[11px] font-medium text-muted-foreground">Synced</span>
            <div className="text-xl font-bold tabular-nums text-foreground mt-0.5">{counts.synced}</div>
          </div>
          <div className="rounded-xl border border-border bg-card p-3" style={{ borderLeftWidth: "3px", borderLeftColor: "var(--theme-forest)" }}>
            <span className="text-[11px] font-medium text-muted-foreground">Graphs Ready</span>
            <div className="text-xl font-bold tabular-nums text-foreground mt-0.5">{counts.graphReady}</div>
          </div>
          <div className="rounded-xl border border-border bg-card p-3" style={{ borderLeftWidth: "3px", borderLeftColor: duplicateRepoGroups.length > 0 ? "var(--theme-amber)" : "var(--theme-slate)" }}>
            <span className="text-[11px] font-medium text-muted-foreground">Duplicate Links</span>
            <div className="text-xl font-bold tabular-nums text-foreground mt-0.5">{duplicateRepoGroups.length}</div>
          </div>
        </div>
      )}

      {duplicateRepoGroups.length > 0 && (
        <Alert variant="warning" title="Duplicate repository links detected">
          {duplicateRepoGroups.map((g) => `${g.repo} (${g.names.join(", ")})`).join(" · ")} — click Re-sync on an existing card instead of creating a new entry, or safely remove unused duplicate cards (GitHub repos are never touched).
        </Alert>
      )}

      {error && !showCreate && <Alert variant="error">{error}</Alert>}

      <AnimatePresence>
        {showCreate && (
          <motion.div
            initial={{ opacity: 0, y: -8 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -8 }}
            transition={{ duration: 0.2 }}
          >
            <Card className="border-primary/40">
              <CardHeader className="pb-3 flex flex-row items-center justify-between">
                <CardTitle className="text-sm font-semibold">Create New Project</CardTitle>
                <Button variant="ghost" size="icon" className="h-7 w-7" onClick={() => setShowCreate(false)}>
                  <X className="h-4 w-4" />
                </Button>
              </CardHeader>
              <CardContent className="space-y-3">
                {error && (
                  <div role="alert">
                    <Alert variant="error">{error}</Alert>
                  </div>
                )}
                <form
                  onSubmit={(event) => {
                    event.preventDefault();
                    void handleCreate();
                  }}
                  className="space-y-3"
                >
                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                    <div className="space-y-1">
                      <label htmlFor="create-project-name" className="text-xs font-medium text-foreground">
                        Project name <span aria-hidden="true">*</span>
                      </label>
                      <Input
                        id="create-project-name"
                        name="name"
                        required
                        placeholder="e.g. Apache ZooKeeper or AttendIQ"
                        value={newName}
                        onChange={(e) => setNewName(e.target.value)}
                        autoFocus
                      />
                    </div>
                    <div className="space-y-1">
                      <label htmlFor="create-project-repo" className="text-xs font-medium text-foreground">
                        GitHub repo (owner/repo)
                      </label>
                      <Input
                        id="create-project-repo"
                        name="repo"
                        autoCorrect="off"
                        autoCapitalize="none"
                        spellCheck={false}
                        placeholder="apache/zookeeper"
                        value={newRepo}
                        onChange={(e) => setNewRepo(e.target.value)}
                        className="font-mono text-xs"
                      />
                    </div>
                    <div className="space-y-1">
                      <label htmlFor="create-project-jira" className="text-xs font-medium text-foreground">
                        Jira project key (optional)
                      </label>
                      <Input
                        id="create-project-jira"
                        name="jira_key"
                        autoCorrect="off"
                        autoCapitalize="characters"
                        spellCheck={false}
                        placeholder="e.g. ZOOKEEPER or ATT"
                        value={newJiraKey}
                        onChange={(e) => setNewJiraKey(e.target.value.toUpperCase())}
                        className="font-mono text-xs"
                      />
                    </div>
                  </div>
                  {publicPresets.length > 0 && (
                    <div className="rounded-lg border border-border/80 bg-secondary/30 p-2.5 space-y-2">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="text-[11px] font-semibold text-foreground">
                          Quick-load complex public repos (GitHub + Live Public Jira ready):
                        </span>
                        <span className="text-[10px] text-muted-foreground">
                          {ghConnected ? "Using your GitHub token (deep history)" : "Public API mode (connect PAT in Settings for 5k/hr)"}
                        </span>
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        {publicPresets.map((preset) => (
                          <button
                            key={preset.full_name}
                            type="button"
                            onClick={() => {
                              setNewName(preset.name);
                              setNewRepo(preset.full_name);
                              setNewJiraKey(preset.jira_project_key ?? "");
                              setNewJiraSiteUrl(preset.jira_site_url ?? "");
                            }}
                            title={`${preset.stack} — ${preset.description}`}
                            className={cn(
                              "inline-flex items-center gap-1.5 rounded-md border bg-card px-2.5 py-1 text-[11px] font-medium text-foreground hover:border-primary/50 hover:bg-primary/5 transition-colors",
                              newRepo === preset.full_name ? "border-primary bg-primary/5" : "border-border"
                            )}
                          >
                            <Github className="h-3 w-3 text-primary" />
                            <span>{preset.full_name}</span>
                            {preset.jira_project_key ? (
                              <span className="rounded bg-[#0052CC]/10 px-1.5 py-0.5 text-[10px] font-semibold text-[#0052CC]">
                                + Jira {preset.jira_project_key}
                              </span>
                            ) : (
                              <span className="text-[10px] text-muted-foreground hidden sm:inline">
                                · {preset.stack.split(" · ")[0]}
                              </span>
                            )}
                          </button>
                        ))}
                      </div>
                    </div>
                  )}
                  <div className="flex justify-end gap-2">
                    <Button type="button" variant="ghost" size="sm" onClick={() => setShowCreate(false)}>
                      Cancel
                    </Button>
                    <Button type="submit" size="sm" loading={creating} disabled={!newName.trim()}>
                      Create Project
                    </Button>
                  </div>
                </form>
              </CardContent>
            </Card>
          </motion.div>
        )}
      </AnimatePresence>

      {!ghConnected && !jiraStatus.connected && !loading && (
        <Alert variant="warning" title="Unified GitHub + Jira Ready (No Jira Account Required)">
          Sync any public GitHub repo (`owner/repo`), try Apache presets like `apache/zookeeper` (+ live public Apache Jira `ZOOKEEPER`), or add Jira tickets &amp; sprints directly on any project card.
        </Alert>
      )}

      {projects.length > 0 && (
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 rounded-xl border bg-card p-3">
          <div className="flex flex-wrap items-center gap-1.5">
            {(
              [
                { id: "all", label: "All", count: counts.all },
                { id: "graph_ready", label: "Graph Ready", count: counts.graphReady },
                { id: "synced", label: "Synced", count: counts.synced },
                { id: "needs_setup", label: "Empty / Needs Sync", count: counts.needsSetup },
              ] as const
            ).map((tab) => {
              const active = filterMode === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setFilterMode(tab.id)}
                  className={cn(
                    "inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors",
                    active
                      ? "bg-primary text-primary-foreground shadow-xs"
                      : "text-muted-foreground hover:text-foreground hover:bg-secondary/60"
                  )}
                >
                  <span>{tab.label}</span>
                  <span
                    className={cn(
                      "rounded-full px-1.5 py-0.2 text-[10px] font-mono",
                      active ? "bg-white/20 text-white" : "bg-secondary text-foreground"
                    )}
                  >
                    {tab.count}
                  </span>
                </button>
              );
            })}
          </div>

          <div className="relative w-full sm:w-64">
            <Search className="absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
            <Input
              placeholder="Filter projects or repos..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="pl-8 h-8 text-xs"
            />
          </div>
        </div>
      )}

      {loading ? (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          {[1, 2].map((i) => (
            <Card key={i}>
              <CardContent className="pt-5 space-y-3">
                <Skeleton className="h-5 w-1/3" />
                <Skeleton className="h-16 w-full" />
              </CardContent>
            </Card>
          ))}
        </div>
      ) : projects.length === 0 ? (
        <Card className="border-dashed">
          <CardContent className="flex flex-col items-center justify-center py-20 text-center">
            <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-primary/10 mb-4">
              <FolderKanban className="h-6 w-6 text-primary" />
            </div>
            <h3 className="font-semibold text-base mb-2">No projects yet</h3>
            <p className="text-sm text-muted-foreground max-w-sm">
              Create a project and link a GitHub repository or Jira project to begin ingesting data.
            </p>
          </CardContent>
        </Card>
      ) : filteredProjects.length === 0 ? (
        <Card className="border-dashed">
          <CardContent className="py-12 text-center">
            <p className="text-sm font-medium text-foreground">No matching projects</p>
            <p className="text-xs text-muted-foreground mt-1">
              Clear your filter or search query to see all {projects.length} projects.
            </p>
            <Button
              variant="outline"
              size="sm"
              className="mt-4"
              onClick={() => {
                setFilterMode("all");
                setSearch("");
              }}
            >
              Show All Projects
            </Button>
          </CardContent>
        </Card>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          {filteredProjects.map((item) => (
            <ProjectCard
              key={item.project.id}
              project={item.project}
              workspaceSlug={workspace}
              ghConnected={ghConnected}
              jiraConnected={jiraStatus.connected}
              jiraSiteUrl={jiraStatus.site_url ?? null}
              syncStatus={item.sync}
              commitCount={item.commitCount}
              prCount={item.prCount}
              issueCount={item.issueCount}
              graphBuilt={item.graphBuilt}
              graphNodes={item.graphNodes}
              isSynced={item.isSynced}
              syncing={
                syncing === item.project.id ||
                item.syncJob?.status === "queued" ||
                item.syncJob?.status === "running"
              }
              syncJobStatus={item.syncJob ?? null}
              syncResult={syncResult?.id === item.project.id ? syncResult.msg : null}
              buildingGraph={buildingGraph === item.project.id}
              graphBuildStatus={item.buildStatus ?? null}
              graphResult={graphResult?.id === item.project.id ? graphResult.msg : null}
              deleting={deletingId === item.project.id}
              onSync={() => handleSync(item.project.id)}
              onBuildGraph={() => handleBuildGraph(item.project.id)}
              onLinkRepo={(repo) => handleLinkRepo(item.project.id, repo)}
              onDelete={() => handleDelete(item.project.id)}
            />
          ))}
        </div>
      )}
    </div>
  );
}

interface ProjectCardProps {
  project: Project;
  workspaceSlug: string;
  ghConnected: boolean;
  jiraConnected: boolean;
  jiraSiteUrl: string | null;
  syncStatus: SyncStatus | undefined;
  commitCount: number;
  prCount: number;
  issueCount: number;
  graphBuilt: boolean;
  graphNodes: number;
  isSynced: boolean;
  syncing: boolean;
  syncJobStatus: SyncJobStatus | null;
  syncResult: string | null;
  buildingGraph: boolean;
  graphBuildStatus: GraphBuildStatus | null;
  graphResult: string | null;
  deleting: boolean;
  onSync: () => void;
  onBuildGraph: () => void;
  onLinkRepo: (repo: string) => void;
  onDelete: () => void;
}

function ProjectCard({
  project,
  workspaceSlug,
  ghConnected,
  jiraConnected,
  jiraSiteUrl,
  syncStatus,
  commitCount,
  prCount,
  issueCount,
  graphBuilt,
  graphNodes,
  isSynced,
  syncing,
  syncJobStatus,
  syncResult,
  buildingGraph,
  graphBuildStatus,
  graphResult,
  deleting,
  onSync,
  onBuildGraph,
  onLinkRepo,
  onDelete,
}: ProjectCardProps) {
  const queryClient = useQueryClient();
  const [showRepoSelect, setShowRepoSelect] = useState(false);
  const [repoSearch, setRepoSearch] = useState("");
  const [jiraKey, setJiraKey] = useState(project.jira_project_key ?? "");
  const [linkedJiraKey, setLinkedJiraKey] = useState(project.jira_project_key ?? "");
  const [selectedJiraSite, setSelectedJiraSite] = useState(
    jiraSiteUrl ?? PUBLIC_JIRA_SITE_OPTIONS[0].url
  );
  const [showJiraLink, setShowJiraLink] = useState(false);
  const [jiraSyncing, setJiraSyncing] = useState(false);
  const [jiraMessage, setJiraMessage] = useState<string | null>(null);
  const [localIssueCount, setLocalIssueCount] = useState(issueCount);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [showJiraTicketsModal, setShowJiraTicketsModal] = useState(false);
  const [ticketKey, setTicketKey] = useState("");
  const [ticketSummary, setTicketSummary] = useState("");
  const [ticketStatus, setTicketStatus] = useState("In Progress");
  const [ticketSprint, setTicketSprint] = useState("Sprint 1");
  const [ticketAssignee, setTicketAssignee] = useState("");
  const [ticketPriority, setTicketPriority] = useState("High");
  const [savingTicket, setSavingTicket] = useState(false);
  const [ticketError, setTicketError] = useState<string | null>(null);
  const jiraDialogRef = useRef<HTMLDialogElement | null>(null);
  const pointerDownOutsideRef = useRef(false);

  const { data: jiraIssues = [], refetch: refetchJiraIssues } = useQuery<JiraIssueItem[]>({
    queryKey: ["jira-issues", workspaceSlug, project.id],
    queryFn: () => jiraApi.listProjectIssues(workspaceSlug, project.id),
    enabled: showJiraTicketsModal,
  });

  useEffect(() => {
    setLocalIssueCount(issueCount);
  }, [issueCount]);

  useEffect(() => {
    setJiraKey(project.jira_project_key ?? "");
    setLinkedJiraKey(project.jira_project_key ?? "");
  }, [project.jira_project_key]);

  useEffect(() => {
    if (jiraSiteUrl) setSelectedJiraSite(jiraSiteUrl);
  }, [jiraSiteUrl]);

  useEffect(() => {
    const dialog = jiraDialogRef.current;
    if (!dialog) return;
    if (showJiraTicketsModal) {
      if (!dialog.open) dialog.showModal();
      const prefix =
        linkedJiraKey ||
        project.name
          .replace(/[^A-Za-z0-9]/g, "")
          .toUpperCase()
          .slice(0, 6) ||
        "PROJ";
      setTicketKey((prev) => prev || `${prefix}-1`);
    } else if (dialog.open) {
      dialog.close();
    }
  }, [showJiraTicketsModal, linkedJiraKey, project.name]);

  const accentColor = graphBuilt ? "#166534" : isSynced ? "#1a48ba" : "#b4690e";
  const statusLabel = graphBuilt
    ? graphNodes > 0
      ? `Graph Ready · ${graphNodes} entities`
      : "Graph Ready"
    : isSynced
    ? "Synced · Build Graph Next"
    : "Needs Sync";

  const cleanRepo = formatRepoLabel(project.github_repo_full_name);

  const handleLinkJira = async () => {
    setJiraMessage(null);
    const siteArg =
      selectedJiraSite === "__workspace__" ? undefined : selectedJiraSite;
    try {
      const linked = await jiraApi.linkProject(
        workspaceSlug,
        project.id,
        jiraKey.trim(),
        siteArg
      );
      setLinkedJiraKey(linked.jira_project_key);
      setJiraKey(linked.jira_project_key);
      setShowJiraLink(false);
      void queryClient.invalidateQueries({ queryKey: ["jira-status", workspaceSlug] });
      void queryClient.invalidateQueries({ queryKey: ["projects", workspaceSlug] });
      setJiraMessage(`Jira project ${linked.jira_project_key} linked (${linked.site_url ?? "connected"}).`);
    } catch (err: unknown) {
      const detail = (err as { response?: { data?: { detail?: string } } })
        ?.response?.data?.detail;
      setJiraMessage(typeof detail === "string" ? detail : "Could not link Jira project.");
    }
  };

  const handleJiraSync = async () => {
    setJiraSyncing(true);
    setJiraMessage(null);
    const siteArg =
      selectedJiraSite === "__workspace__" ? undefined : selectedJiraSite;
    try {
      const result = await jiraApi.syncProject(workspaceSlug, project.id, siteArg);
      const status = await githubApi.syncStatus(workspaceSlug, project.id);
      setLocalIssueCount(status.issue_count);
      void queryClient.invalidateQueries({ queryKey: ["jira-status", workspaceSlug] });
      void queryClient.invalidateQueries({ queryKey: ["jira-issues", workspaceSlug, project.id] });
      void queryClient.invalidateQueries({ queryKey: ["overview", workspaceSlug] });
      void queryClient.invalidateQueries({ queryKey: ["copilot-context", workspaceSlug] });
      setJiraMessage(`✓ Synced ${result.issues_ingested} Jira issues. Rebuild graph to connect them.`);
    } catch (err: unknown) {
      const detail = (err as { response?: { data?: { detail?: string } } })
        ?.response?.data?.detail;
      setJiraMessage(typeof detail === "string" ? detail : "Jira issue sync failed.");
    } finally {
      setJiraSyncing(false);
    }
  };

  const handleSaveManualTicket = async () => {
    if (!ticketKey.trim() || !ticketSummary.trim()) return;
    setSavingTicket(true);
    setTicketError(null);
    try {
      const created = await jiraApi.createManualIssue(workspaceSlug, project.id, {
        issue_key: ticketKey.trim().toUpperCase(),
        summary: ticketSummary.trim(),
        status: ticketStatus,
        sprint_name: ticketSprint.trim() || undefined,
        assignee: ticketAssignee.trim() || undefined,
        priority: ticketPriority,
      });
      const prefix = created.issue_key.split("-")[0];
      if (!linkedJiraKey && prefix) {
        setLinkedJiraKey(prefix);
        setJiraKey(prefix);
      }
      const status = await githubApi.syncStatus(workspaceSlug, project.id);
      setLocalIssueCount(status.issue_count);
      setTicketSummary("");
      const num = Number(created.issue_key.split("-")[1] ?? "1");
      setTicketKey(`${prefix}-${Number.isFinite(num) ? num + 1 : 2}`);
      await refetchJiraIssues();
      void queryClient.invalidateQueries({ queryKey: ["projects", workspaceSlug] });
      void queryClient.invalidateQueries({ queryKey: ["copilot-context", workspaceSlug] });
      setJiraMessage(`✓ Saved Jira ticket ${created.issue_key}. Updating knowledge graph...`);
      onBuildGraph();
    } catch (err: unknown) {
      const detail = (err as { response?: { data?: { detail?: string } } })
        ?.response?.data?.detail;
      setTicketError(typeof detail === "string" ? detail : "Could not save Jira ticket.");
    } finally {
      setSavingTicket(false);
    }
  };

  const handleDeleteManualTicket = async (issueId: string) => {
    try {
      await jiraApi.deleteManualIssue(workspaceSlug, project.id, issueId);
      const status = await githubApi.syncStatus(workspaceSlug, project.id);
      setLocalIssueCount(status.issue_count);
      await refetchJiraIssues();
      void queryClient.invalidateQueries({ queryKey: ["copilot-context", workspaceSlug] });
    } catch {
      // Keep visible in dialog if delete fails
    }
  };

  return (
    <Card className="relative overflow-hidden flex flex-col justify-between">
      <div className="absolute inset-x-0 top-0 h-[3px]" style={{ backgroundColor: accentColor }} />

      <CardHeader className="pb-3 pt-5">
        <div className="flex items-start justify-between gap-2">
          <div className="flex items-start gap-2.5 min-w-0">
            <span
              className="h-8 w-8 rounded-lg flex items-center justify-center shrink-0 mt-0.5"
              style={{ backgroundColor: `${accentColor}16`, color: accentColor }}
            >
              <FolderKanban className="h-4 w-4" />
            </span>
            <div className="min-w-0">
              <div className="flex items-center gap-2 flex-wrap">
                <CardTitle className="text-base font-semibold truncate">{project.name}</CardTitle>
                <span
                  className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold"
                  style={{ backgroundColor: `${accentColor}16`, color: accentColor }}
                >
                  {graphBuilt && <CheckCircle2 className="h-2.5 w-2.5" />}
                  {statusLabel}
                </span>
              </div>

              <div className="flex flex-wrap items-center gap-2 mt-1">
                {cleanRepo ? (
                  <span className="inline-flex items-center gap-1 text-xs font-mono text-muted-foreground">
                    <Github className="h-3 w-3" />
                    {cleanRepo}
                  </span>
                ) : (
                  <span className="text-xs text-muted-foreground">No repository linked</span>
                )}
                {linkedJiraKey && (
                  <Badge variant="warning" className="text-[10px] font-mono">
                    Jira: {linkedJiraKey}
                  </Badge>
                )}
              </div>
            </div>
          </div>

          <div className="shrink-0">
            {!confirmDelete ? (
              <Button
                variant="ghost"
                size="icon"
                className="h-8 w-8 text-muted-foreground hover:text-destructive"
                title="Remove project"
                aria-label={`Remove ${project.name}`}
                onClick={() => setConfirmDelete(true)}
              >
                <Trash2 className="h-4 w-4" />
              </Button>
            ) : (
              <div className="flex items-center gap-1 rounded-lg border border-destructive/30 bg-destructive/8 px-1.5 py-1">
                <Button
                  size="sm"
                  variant="destructive"
                  className="h-6 px-2 text-[11px]"
                  loading={deleting}
                  onClick={onDelete}
                >
                  Delete
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  className="h-6 px-1.5 text-[11px]"
                  disabled={deleting}
                  onClick={() => setConfirmDelete(false)}
                >
                  Cancel
                </Button>
              </div>
            )}
          </div>
        </div>
      </CardHeader>

      <CardContent className="space-y-3 pt-0">
        {project.description && (
          <p className="text-[11.5px] text-muted-foreground line-clamp-2 leading-relaxed">
            {project.description.split(" | README:")[0]}
          </p>
        )}
        <div className="grid grid-cols-3 gap-2 rounded-xl border border-border/70 bg-secondary/35 p-2.5 text-center">
          <div>
            <div className="text-sm font-bold font-mono text-foreground">{commitCount}</div>
            <div className="text-[11px] text-muted-foreground flex items-center justify-center gap-1">
              <GitCommit className="h-3 w-3 text-[#4b3fa8]" />
              Commits
            </div>
          </div>
          <div className="border-x border-border/60">
            <div className="text-sm font-bold font-mono text-foreground">{prCount}</div>
            <div className="text-[11px] text-muted-foreground flex items-center justify-center gap-1">
              <GitPullRequest className="h-3 w-3 text-[#166534]" />
              PRs
            </div>
          </div>
          <div>
            <div className="text-sm font-bold font-mono text-foreground">{localIssueCount}</div>
            <div className="text-[11px] text-muted-foreground flex items-center justify-center gap-1">
              <CircleDot className="h-3 w-3 text-[#b8432f]" />
              Issues
            </div>
          </div>
        </div>

        {(syncStatus?.synced_at || project.synced_at) && (
          <div className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
            <Clock className="h-3 w-3" />
            <span>
              Last synced {formatRelativeTime((syncStatus?.synced_at ?? project.synced_at)!)}
            </span>
          </div>
        )}

        {syncJobStatus &&
          (syncJobStatus.status === "queued" || syncJobStatus.status === "running") && (
            <div className="space-y-1.5" role="status" aria-live="polite">
              <div className="flex items-center justify-between text-xs">
                <span className="truncate pr-2">{syncJobStatus.message}</span>
                <span className="font-mono shrink-0">{syncJobStatus.progress}%</span>
              </div>
              <progress
                className="h-2 w-full accent-primary"
                max={100}
                value={syncJobStatus.progress}
                aria-label="Repository sync progress"
              />
            </div>
          )}

        {syncResult && (
          <Alert variant={isErrorMessage(syncResult) ? "error" : "success"}>
            {formatSyncMessage(syncResult)}
          </Alert>
        )}

        {graphResult && (
          <Alert
            variant={
              graphBuildStatus?.status === "failed" || isErrorMessage(graphResult)
                ? "error"
                : "success"
            }
          >
            {graphResult}
          </Alert>
        )}

        {graphBuildStatus &&
          (graphBuildStatus.status === "queued" || graphBuildStatus.status === "running") && (
            <div className="space-y-1.5" role="status" aria-live="polite">
              <div className="flex items-center justify-between text-xs">
                <span>{graphBuildStatus.message}</span>
                <span className="font-mono">{graphBuildStatus.progress}%</span>
              </div>
              <progress
                className="h-2 w-full accent-primary"
                max={100}
                value={graphBuildStatus.progress}
                aria-label="Graph build progress"
              />
            </div>
          )}

        {jiraMessage && (
          <div role="status" aria-live="polite">
            <Alert variant={isErrorMessage(jiraMessage) ? "error" : "success"}>
              {jiraMessage}
            </Alert>
          </div>
        )}

        <div>
          {showJiraLink ? (
            <form
              onSubmit={(event) => {
                event.preventDefault();
                void handleLinkJira();
              }}
              className="space-y-2 rounded-lg border border-border/80 bg-secondary/20 p-2.5"
            >
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                <div className="space-y-1">
                  <label htmlFor={`jira-site-${project.id}`} className="text-[11px] font-medium text-foreground">
                    Jira Server
                  </label>
                  <select
                    id={`jira-site-${project.id}`}
                    value={selectedJiraSite}
                    onChange={(event) => setSelectedJiraSite(event.target.value)}
                    className="h-9 w-full rounded-md border border-input bg-background px-2.5 text-xs text-foreground"
                  >
                    {jiraConnected && (
                      <option value="__workspace__">
                        Connected Workspace Jira ({jiraSiteUrl ?? "Cloud"})
                      </option>
                    )}
                    {PUBLIC_JIRA_SITE_OPTIONS.map((opt) => (
                      <option key={opt.url} value={opt.url}>
                        {opt.label}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="space-y-1">
                  <label htmlFor={`jira-key-${project.id}`} className="text-[11px] font-medium text-foreground">
                    Jira Project Key
                  </label>
                  <Input
                    id={`jira-key-${project.id}`}
                    autoCorrect="off"
                    autoCapitalize="characters"
                    spellCheck={false}
                    placeholder="e.g. ZOOKEEPER or HDDS"
                    value={jiraKey}
                    onChange={(event) => setJiraKey(event.target.value.toUpperCase())}
                    className="h-9 font-mono text-xs"
                  />
                </div>
              </div>
              <div className="flex items-center justify-end gap-1.5">
                <Button type="button" size="sm" variant="ghost" onClick={() => setShowJiraLink(false)}>
                  Cancel
                </Button>
                <Button type="submit" size="sm" disabled={!jiraKey.trim()}>
                  Link Jira
                </Button>
              </div>
            </form>
          ) : (
            <div className="flex flex-wrap gap-1.5">
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-7 text-xs"
                onClick={() => setShowJiraLink(true)}
              >
                {linkedJiraKey ? `Jira: ${linkedJiraKey}` : "Link Public / Cloud Jira"}
              </Button>
              {linkedJiraKey && (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="h-7 text-xs"
                  onClick={handleJiraSync}
                  disabled={jiraSyncing}
                >
                  <RefreshCw className={`mr-1 h-3 w-3 ${jiraSyncing ? "animate-spin" : ""}`} />
                  {jiraSyncing ? "Syncing Jira..." : "Sync Jira"}
                </Button>
              )}
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-7 text-xs gap-1"
                onClick={() => setShowJiraTicketsModal(true)}
              >
                <Layers className="h-3 w-3" />
                Jira Sprints &amp; Tickets
              </Button>
            </div>
          )}
        </div>

        <dialog
          ref={jiraDialogRef}
          aria-labelledby={`jira-dialog-title-${project.id}`}
          onClose={() => setShowJiraTicketsModal(false)}
          onPointerDown={(event) => {
            const dialog = jiraDialogRef.current;
            if (!dialog) return;
            const r = dialog.getBoundingClientRect();
            pointerDownOutsideRef.current =
              event.clientX < r.left ||
              event.clientX > r.right ||
              event.clientY < r.top ||
              event.clientY > r.bottom;
          }}
          onPointerUp={(event) => {
            const dialog = jiraDialogRef.current;
            if (!dialog || !pointerDownOutsideRef.current) return;
            const r = dialog.getBoundingClientRect();
            const isOut =
              event.clientX < r.left ||
              event.clientX > r.right ||
              event.clientY < r.top ||
              event.clientY > r.bottom;
            pointerDownOutsideRef.current = false;
            if (isOut) dialog.close();
          }}
          className="m-auto w-[min(94vw,42rem)] max-h-[85vh] overflow-y-auto overscroll-contain rounded-xl border border-border bg-card p-0 text-foreground shadow-2xl backdrop:bg-black/50 backdrop:backdrop-blur-[1px]"
        >
          <div className="p-5 space-y-4">
            <div className="flex items-start justify-between gap-3">
              <div>
                <h1 id={`jira-dialog-title-${project.id}`} className="text-base font-semibold">
                  Jira Tickets &amp; Sprints — {project.name}
                </h1>
                <p className="text-xs text-muted-foreground mt-0.5">
                  Add Jira tickets &amp; sprint goals for your own repositories, or inspect synced Jira issues linked to GitHub commits.
                </p>
              </div>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                className="h-7 w-7 shrink-0"
                aria-label="Close Jira tickets dialog"
                onClick={() => jiraDialogRef.current?.close()}
              >
                <X className="h-4 w-4" />
              </Button>
            </div>

            {ticketError && (
              <div role="alert">
                <Alert variant="error">{ticketError}</Alert>
              </div>
            )}

            <form
              onSubmit={(event) => {
                event.preventDefault();
                void handleSaveManualTicket();
              }}
              className="space-y-3 rounded-lg border border-border/80 bg-secondary/20 p-3"
            >
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                <div className="space-y-1">
                  <label htmlFor={`ticket-key-${project.id}`} className="text-xs font-medium">
                    Issue Key <span aria-hidden="true">*</span>
                  </label>
                  <Input
                    id={`ticket-key-${project.id}`}
                    required
                    autoFocus
                    autoCorrect="off"
                    autoCapitalize="characters"
                    spellCheck={false}
                    placeholder="e.g. ATT-1"
                    value={ticketKey}
                    onChange={(e) => setTicketKey(e.target.value.toUpperCase())}
                    className="font-mono text-xs"
                  />
                </div>
                <div className="space-y-1 sm:col-span-2">
                  <label htmlFor={`ticket-summary-${project.id}`} className="text-xs font-medium">
                    Summary <span aria-hidden="true">*</span>
                  </label>
                  <Input
                    id={`ticket-summary-${project.id}`}
                    required
                    placeholder="e.g. Add face verification confidence check in attendance flow"
                    value={ticketSummary}
                    onChange={(e) => setTicketSummary(e.target.value)}
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
                <div className="space-y-1">
                  <label htmlFor={`ticket-status-${project.id}`} className="text-xs font-medium">
                    Status
                  </label>
                  <select
                    id={`ticket-status-${project.id}`}
                    value={ticketStatus}
                    onChange={(e) => setTicketStatus(e.target.value)}
                    className="h-9 w-full rounded-md border border-input bg-background px-2 text-xs"
                  >
                    <option value="To Do">To Do</option>
                    <option value="In Progress">In Progress</option>
                    <option value="In Review">In Review</option>
                    <option value="Done">Done</option>
                  </select>
                </div>
                <div className="space-y-1">
                  <label htmlFor={`ticket-priority-${project.id}`} className="text-xs font-medium">
                    Priority
                  </label>
                  <select
                    id={`ticket-priority-${project.id}`}
                    value={ticketPriority}
                    onChange={(e) => setTicketPriority(e.target.value)}
                    className="h-9 w-full rounded-md border border-input bg-background px-2 text-xs"
                  >
                    <option value="Highest">Highest</option>
                    <option value="High">High</option>
                    <option value="Medium">Medium</option>
                    <option value="Low">Low</option>
                  </select>
                </div>
                <div className="space-y-1">
                  <label htmlFor={`ticket-sprint-${project.id}`} className="text-xs font-medium">
                    Sprint / Release
                  </label>
                  <Input
                    id={`ticket-sprint-${project.id}`}
                    placeholder="Sprint 1"
                    value={ticketSprint}
                    onChange={(e) => setTicketSprint(e.target.value)}
                    className="text-xs"
                  />
                </div>
                <div className="space-y-1">
                  <label htmlFor={`ticket-assignee-${project.id}`} className="text-xs font-medium">
                    Assignee
                  </label>
                  <Input
                    id={`ticket-assignee-${project.id}`}
                    placeholder="Developer name"
                    value={ticketAssignee}
                    onChange={(e) => setTicketAssignee(e.target.value)}
                    className="text-xs"
                  />
                </div>
              </div>

              <div className="flex items-center justify-between gap-2 pt-1">
                <span className="text-[11px] text-muted-foreground">
                  Tip: Reference {ticketKey || "PROJ-1"} in commits or PRs to trace code ↔ Jira automatically.
                </span>
                <Button
                  type="submit"
                  size="sm"
                  loading={savingTicket}
                  disabled={!ticketKey.trim() || !ticketSummary.trim()}
                >
                  Save Ticket &amp; Update Graph
                </Button>
              </div>
            </form>

            <div className="space-y-2">
              <div className="flex items-center justify-between text-xs font-semibold text-muted-foreground">
                <span>Jira Tickets in Graph ({jiraIssues.length})</span>
                {linkedJiraKey && <span className="font-mono">{linkedJiraKey}</span>}
              </div>
              {jiraIssues.length === 0 ? (
                <p className="text-xs text-muted-foreground py-4 text-center border border-dashed rounded-lg">
                  No Jira tickets added yet. Add a ticket above or link a public Jira key (like ZOOKEEPER).
                </p>
              ) : (
                <div className="max-h-56 overflow-y-auto space-y-1.5 pr-1">
                  {jiraIssues.map((ticket) => (
                    <div
                      key={ticket.id}
                      className="flex items-start justify-between gap-2 rounded-lg border border-border/70 bg-background px-3 py-2 text-xs"
                    >
                      <div className="min-w-0 space-y-0.5">
                        <div className="flex items-center gap-1.5 flex-wrap">
                          <span className="font-mono font-semibold text-[#0052CC]">
                            {ticket.issue_key}
                          </span>
                          <Badge variant={ticket.is_closed ? "success" : "warning"} className="text-[10px]">
                            {ticket.status}
                          </Badge>
                          {ticket.sprint_name && (
                            <span className="rounded bg-secondary px-1.5 py-0.5 text-[10px] text-foreground">
                              {ticket.sprint_name}
                            </span>
                          )}
                          {ticket.assignee && (
                            <span className="text-[10px] text-muted-foreground">
                              · {ticket.assignee}
                            </span>
                          )}
                        </div>
                        <p className="text-foreground/90 truncate">{ticket.summary}</p>
                      </div>
                      {!ticket.url && (
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon"
                          className="h-6 w-6 shrink-0 text-muted-foreground hover:text-destructive"
                          aria-label={`Delete ${ticket.issue_key}`}
                          onClick={() => void handleDeleteManualTicket(ticket.id)}
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </Button>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </dialog>

        <AnimatePresence>
          {showRepoSelect && !project.github_repo_full_name && (
            <motion.div
              initial={{ opacity: 0, height: 0 }}
              animate={{ opacity: 1, height: "auto" }}
              exit={{ opacity: 0, height: 0 }}
              className="flex gap-2"
            >
              <Input
                placeholder="owner/repo or https://github.com/owner/repo"
                value={repoSearch}
                onChange={(e) => setRepoSearch(e.target.value)}
                className="font-mono text-xs"
              />
              <Button
                size="sm"
                onClick={() => {
                  onLinkRepo(repoSearch.trim());
                  setShowRepoSelect(false);
                }}
                disabled={!repoSearch.trim().includes("/")}
              >
                Link
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setShowRepoSelect(false)}>
                <X className="h-4 w-4" />
              </Button>
            </motion.div>
          )}
        </AnimatePresence>

        <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-border/60">
          {!project.github_repo_full_name && (
            <Button
              variant="outline"
              size="sm"
              className="gap-1.5"
              onClick={() => setShowRepoSelect(true)}
            >
              <Github className="h-3.5 w-3.5" />
              Link Repo
            </Button>
          )}
          {project.github_repo_full_name && (
            <Button
              variant="outline"
              size="sm"
              className="gap-1.5"
              onClick={onSync}
              disabled={syncing}
            >
              <RefreshCw className={`h-3.5 w-3.5 ${syncing ? "animate-spin" : ""}`} />
              {syncing
                ? `Syncing ${syncJobStatus?.progress ?? 0}%`
                : isSynced
                ? "Re-sync & Rebuild"
                : "Sync & Build"}
            </Button>
          )}

          {(commitCount > 0 || localIssueCount > 0 || Boolean(linkedJiraKey)) && (
            <Button
              variant={graphBuilt ? "outline" : "default"}
              size="sm"
              className="gap-1.5"
              onClick={onBuildGraph}
              disabled={buildingGraph}
            >
              <Network className={`h-3.5 w-3.5 ${buildingGraph ? "animate-pulse" : ""}`} />
              {buildingGraph
                ? `${graphBuildStatus?.progress ?? 0}%`
                : graphBuilt
                ? "Rebuild Graph"
                : "Build Graph"}
            </Button>
          )}

          {graphBuilt && (
            <div className="ml-auto flex items-center gap-1.5">
              <Button asChild size="sm" variant="default" className="gap-1.5 h-8">
                <Link
                  href={`/${workspaceSlug}/graph?project=${project.id}`}
                  onClick={() => useAuthStore.getState().setSelectedProjectId(project.id)}
                >
                  <span>Graph</span>
                  <ExternalLink className="h-3 w-3" />
                </Link>
              </Button>
              <Button asChild size="sm" variant="outline" className="gap-1.5 h-8">
                <Link
                  href={`/${workspaceSlug}/copilot?project=${project.id}`}
                  onClick={() => useAuthStore.getState().setSelectedProjectId(project.id)}
                >
                  <MessageSquareCode className="h-3.5 w-3.5" />
                  <span>Copilot</span>
                </Link>
              </Button>
            </div>
          )}
        </div>
      </CardContent>
    </Card>
  );
}
