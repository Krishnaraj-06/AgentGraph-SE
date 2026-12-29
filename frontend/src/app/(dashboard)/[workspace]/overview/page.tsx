"use client";

import { use } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { motion } from "framer-motion";
import {
  ArrowRight,
  CheckCircle2,
  FolderKanban,
  GitBranch,
  GitCommit,
  GitPullRequest,
  MessageSquareCode,
  Network,
  Users,
  Zap,
} from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { SkeletonCard } from "@/components/ui/skeleton";
import { overviewApi } from "@/lib/overview-api";
import { copilotApi } from "@/lib/copilot-api";
import { formatRelativeTime } from "@/lib/utils";
import { useAuthStore } from "@/lib/store";

interface Props {
  params: Promise<{ workspace: string }>;
}

const CONTRIBUTOR_PALETTE = [
  "#1a48ba",
  "#4b3fa8",
  "#166534",
  "#b4690e",
  "#0e6e7d",
];

const PROJECT_BADGE_STYLES = [
  "bg-[#1a48ba]/10 text-[#1a48ba] dark:text-[#93b4fc] border-[#1a48ba]/20",
  "bg-[#4b3fa8]/10 text-[#4b3fa8] dark:text-[#a89ff5] border-[#4b3fa8]/20",
  "bg-[#166534]/10 text-[#166534] dark:text-[#6ee7b7] border-[#166534]/20",
  "bg-[#b4690e]/10 text-[#b4690e] dark:text-[#fcd34d] border-[#b4690e]/20",
  "bg-[#0e6e7d]/10 text-[#0e6e7d] dark:text-[#67e8f9] border-[#0e6e7d]/20",
];

function getProjectBadgeClass(name: string) {
  let hash = 0;
  for (let i = 0; i < name.length; i++) {
    hash = (hash * 31 + name.charCodeAt(i)) >>> 0;
  }
  return PROJECT_BADGE_STYLES[hash % PROJECT_BADGE_STYLES.length];
}

export default function OverviewPage({ params }: Props) {
  const { workspace } = use(params);
  const setSelectedProjectId = useAuthStore((s) => s.setSelectedProjectId);

  const { data, isLoading } = useQuery({
    queryKey: ["overview", workspace],
    queryFn: () => overviewApi.getStats(workspace),
    refetchInterval: 60_000,
  });

  const { data: contexts = [] } = useQuery({
    queryKey: ["copilot-context", workspace],
    queryFn: () => copilotApi.getContext(workspace).catch(() => []),
  });

  const hasData = !!(data && (data.total_commits > 0 || data.total_projects > 0));
  const totalPrs = (data?.open_prs ?? 0) + (data?.merged_prs ?? 0);
  const builtGraphsCount = contexts.filter((c) => c.graph_available).length;
  const maxContributorCommits = Math.max(
    1,
    ...(data?.top_contributors.map((c) => c.commits) ?? [1])
  );

  return (
    <div className="space-y-4 animate-fade-in">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <p className="text-xs text-muted-foreground">
            {hasData
              ? `${data?.total_projects ?? 0} projects · ${data?.synced_projects ?? 0} synced · ${data?.total_commits ?? 0} commits across workspace`
              : "Connect GitHub and Jira to build your project graph and unlock AI Copilot."}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button asChild size="sm" variant="outline" className="gap-1.5 bg-card h-8 text-xs">
            <Link href={`/${workspace}/graph`}>
              <GitBranch className="h-3.5 w-3.5 text-[#1a48ba] dark:text-[#5482f4]" />
              <span>Knowledge Graph</span>
            </Link>
          </Button>
          <Button asChild size="sm" className="gap-1.5 h-8 text-xs">
            <Link href={`/${workspace}/copilot`}>
              <MessageSquareCode className="h-3.5 w-3.5" />
              <span>Ask AI Copilot</span>
            </Link>
          </Button>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {isLoading && !data ? (
          Array.from({ length: 4 }).map((_, i) => <SkeletonCard key={i} />)
        ) : (
          <>
            <StatCard
              label="Total Commits"
              value={data?.total_commits ?? 0}
              sub={`${data?.commits_7d ?? 0} in last 7 days`}
              icon={GitCommit}
              accentColor="#4b3fa8"
              active={hasData}
            />
            <StatCard
              label="Pull Requests"
              value={totalPrs}
              sub={`${data?.open_prs ?? 0} open · ${data?.merged_prs ?? 0} merged`}
              icon={GitPullRequest}
              accentColor="#166534"
              active={hasData}
            />
            <StatCard
              label="Projects"
              value={data?.total_projects ?? 0}
              sub={`${data?.synced_projects ?? 0} synced · ${builtGraphsCount} graph${builtGraphsCount === 1 ? "" : "s"}`}
              icon={FolderKanban}
              accentColor="#b4690e"
              active={hasData}
            />
            <StatCard
              label="Contributors"
              value={data?.top_contributors.length ?? 0}
              sub="active developers"
              icon={Users}
              accentColor="#1a48ba"
              active={hasData}
            />
          </>
        )}
      </div>

      {!hasData && !isLoading ? (
        <Card className="border-dashed">
          <CardContent className="flex flex-col items-center justify-center py-16 text-center">
            <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-primary/10 mb-4">
              <Zap className="h-6 w-6 text-primary" />
            </div>
            <h3 className="font-semibold text-base mb-2">No project connected yet</h3>
            <p className="text-sm text-muted-foreground max-w-sm">
              Connect a GitHub repository and Jira project to start building your Engineering
              Knowledge Graph and unlock AI-powered insights.
            </p>
            <div className="flex gap-3 mt-6">
              <Button asChild>
                <Link href={`/${workspace}/settings`} className="gap-2">
                  Connect GitHub
                  <ArrowRight className="h-4 w-4" />
                </Link>
              </Button>
              <Button asChild variant="outline">
                <Link href={`/${workspace}/projects`}>View Projects</Link>
              </Button>
            </div>
          </CardContent>
        </Card>
      ) : hasData ? (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1.45fr)_370px] items-start">
          {/* Left Main Stage: Repositories + Recent Commits */}
          <div className="space-y-4">
            {contexts.length > 0 && (
              <Card>
                <CardHeader className="pb-3 flex flex-row items-center justify-between">
                  <CardTitle className="text-sm font-semibold flex items-center gap-2">
                    <Network className="h-4 w-4 text-primary" />
                    Projects &amp; Graph Readiness
                  </CardTitle>
                  <Link
                    href={`/${workspace}/projects`}
                    className="text-xs font-medium text-primary hover:underline inline-flex items-center gap-1"
                  >
                    <span>Manage</span>
                    <ArrowRight className="h-3 w-3" />
                  </Link>
                </CardHeader>
                <CardContent>
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                    {contexts.map((proj) => (
                      <div
                        key={proj.project_id}
                        className="rounded-xl border border-border bg-secondary/25 p-3.5 flex flex-col justify-between gap-3 hover:border-foreground/20 transition-colors"
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0">
                            <div className="flex items-center gap-2">
                              <span className="font-semibold text-sm text-foreground truncate">
                                {proj.project_name}
                              </span>
                              {proj.jira_project_key && (
                                <Badge variant="warning" className="font-mono text-[10px]">
                                  {proj.jira_project_key}
                                </Badge>
                              )}
                            </div>
                            <p className="text-xs text-muted-foreground font-mono truncate mt-0.5">
                              {proj.github_repo ?? "No GitHub repo linked"}
                            </p>
                          </div>

                          {proj.graph_available ? (
                            <Link
                              href={`/${workspace}/graph?project=${proj.project_id}`}
                              onClick={() => setSelectedProjectId(proj.project_id)}
                              className="inline-flex items-center gap-1 rounded-full bg-[#166534]/12 text-[#166534] dark:bg-[#2ea86f]/15 dark:text-[#6ee7b7] px-2.5 py-0.5 text-[11px] font-medium shrink-0 hover:opacity-85 transition-opacity"
                            >
                              <CheckCircle2 className="h-3 w-3" />
                              <span>{proj.graph_nodes_count} nodes</span>
                            </Link>
                          ) : (
                            <Link
                              href={`/${workspace}/projects`}
                              className="inline-flex items-center gap-1 rounded-full bg-[#b4690e]/12 text-[#b4690e] dark:bg-[#e09a3e]/15 dark:text-[#fcd34d] px-2.5 py-0.5 text-[11px] font-medium shrink-0 hover:opacity-85 transition-opacity"
                            >
                              <span>{proj.total_commits > 0 ? "Build graph" : "Sync needed"}</span>
                            </Link>
                          )}
                        </div>

                        <div className="flex items-center justify-between pt-2 border-t border-border/60 text-xs">
                          <div className="flex items-center gap-3 text-muted-foreground font-mono text-[11px]">
                            <span>{proj.total_commits} commits</span>
                            <span>{proj.total_pull_requests} PRs</span>
                            <span>{proj.total_issues} issues</span>
                          </div>

                          <div className="flex items-center gap-2">
                            <Link
                              href={`/${workspace}/graph?project=${proj.project_id}`}
                              onClick={() => setSelectedProjectId(proj.project_id)}
                              className="text-[11px] font-medium text-primary hover:underline"
                            >
                              Graph
                            </Link>
                            <span className="text-border">·</span>
                            <Link
                              href={`/${workspace}/copilot?project=${proj.project_id}`}
                              onClick={() => setSelectedProjectId(proj.project_id)}
                              className="text-[11px] font-medium text-[#166534] dark:text-[#6ee7b7] hover:underline"
                            >
                              Copilot
                            </Link>
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>
                </CardContent>
              </Card>
            )}

            <Card>
              <CardHeader className="pb-3">
                <CardTitle className="text-sm font-semibold flex items-center gap-2">
                  <GitCommit className="h-4 w-4 text-[#4b3fa8] dark:text-[#a89ff5]" />
                  Recent Commits
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-1">
                {!data || data.recent_commits.length === 0 ? (
                  <p className="text-sm text-muted-foreground">No commits yet.</p>
                ) : (
                  data.recent_commits.map((c, i) => (
                    <motion.div
                      key={c.id}
                      initial={{ opacity: 0, x: -6 }}
                      animate={{ opacity: 1, x: 0 }}
                      transition={{ delay: i * 0.03 }}
                      className="flex items-start gap-3 py-2.5 border-b border-border/60 last:border-0"
                    >
                      <code className="text-[11px] font-mono bg-secondary px-1.5 py-0.5 rounded text-foreground/80 shrink-0 mt-0.5">
                        {c.sha}
                      </code>
                      <div className="flex-1 min-w-0">
                        <p className="text-sm font-medium truncate text-foreground">
                          {c.message}
                        </p>
                        <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground mt-1">
                          <span>{c.author}</span>
                          <span>·</span>
                          <span>{formatRelativeTime(c.committed_at)}</span>
                          {c.project_name && (
                            <span
                              className={`inline-flex items-center rounded-md border px-1.5 py-0.2 text-[10px] font-medium ${getProjectBadgeClass(
                                c.project_name
                              )}`}
                            >
                              {c.project_name}
                            </span>
                          )}
                        </div>
                      </div>
                    </motion.div>
                  ))
                )}
              </CardContent>
            </Card>
          </div>

          {/* Right Rail: Contributors + PR Breakdown */}
          <div className="space-y-4">
              <Card>
                <CardHeader className="pb-3">
                  <CardTitle className="text-sm font-semibold flex items-center gap-2">
                    <Users className="h-4 w-4 text-[#1a48ba] dark:text-[#5482f4]" />
                    Contributor Share
                  </CardTitle>
                </CardHeader>
                <CardContent className="space-y-3">
                  {data?.top_contributors.map((c, i) => {
                    const color = CONTRIBUTOR_PALETTE[i % CONTRIBUTOR_PALETTE.length];
                    const widthPct = Math.max(
                      8,
                      Math.round((c.commits / maxContributorCommits) * 100)
                    );
                    return (
                      <div key={c.name} className="space-y-1.5">
                        <div className="flex items-center justify-between gap-3 text-xs">
                          <div className="flex items-center gap-2 min-w-0">
                            <span
                              className="h-6 w-6 rounded-full flex items-center justify-center text-[11px] font-bold text-white shrink-0"
                              style={{ backgroundColor: color }}
                            >
                              {c.name[0]?.toUpperCase()}
                            </span>
                            <span className="font-medium text-foreground truncate">
                              {c.name}
                            </span>
                          </div>
                          <span className="font-mono text-muted-foreground shrink-0">
                            {c.commits} commits
                          </span>
                        </div>
                        <div className="h-2 w-full rounded-full bg-secondary overflow-hidden">
                          <div
                            className="h-full rounded-full transition-all duration-500"
                            style={{ width: `${widthPct}%`, backgroundColor: color }}
                          />
                        </div>
                      </div>
                    );
                  })}
                </CardContent>
              </Card>

              <Card>
                <CardHeader className="pb-3">
                  <CardTitle className="text-sm font-semibold flex items-center gap-2">
                    <GitPullRequest className="h-4 w-4 text-[#166534] dark:text-[#2ea86f]" />
                    Pull Request Status
                  </CardTitle>
                </CardHeader>
                <CardContent className="space-y-2.5">
                  {!data || data.pr_breakdown.length === 0 ? (
                    <p className="text-sm text-muted-foreground">No pull requests yet.</p>
                  ) : (
                    data.pr_breakdown.map((pr) => {
                      const dotColor =
                        pr.state === "open"
                          ? "#166534"
                          : pr.state === "merged"
                          ? "#1a48ba"
                          : "#6b7280";
                      return (
                        <div
                          key={pr.state}
                          className="flex items-center justify-between rounded-lg bg-secondary/40 px-3 py-2"
                        >
                          <div className="flex items-center gap-2">
                            <span
                              className="h-2.5 w-2.5 rounded-full"
                              style={{ backgroundColor: dotColor }}
                            />
                            <span className="text-sm font-medium capitalize text-foreground">
                              {pr.state}
                            </span>
                          </div>
                          <Badge variant="outline" className="font-mono">
                            {pr.count}
                          </Badge>
                        </div>
                      );
                    })
                  )}
                </CardContent>
              </Card>
          </div>
        </div>
      ) : null}
    </div>
  );
}

function StatCard({
  label,
  value,
  sub,
  icon: Icon,
  accentColor,
  active,
}: {
  label: string;
  value: number;
  sub: string;
  icon: React.ElementType;
  accentColor: string;
  active: boolean;
}) {
  return (
    <Card className="relative overflow-hidden">
      <div
        className="absolute inset-x-0 top-0 h-[3px]"
        style={{ backgroundColor: accentColor }}
      />
      <CardHeader className="pb-2 pt-5">
        <div className="flex items-center justify-between">
          <CardTitle className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
            {label}
          </CardTitle>
          <span
            className="h-7 w-7 rounded-lg flex items-center justify-center"
            style={{ backgroundColor: `${accentColor}18`, color: accentColor }}
          >
            <Icon className="h-4 w-4" />
          </span>
        </div>
      </CardHeader>
      <CardContent>
        <div className="text-3xl font-bold tracking-tight text-foreground">
          {active ? value : "—"}
        </div>
        <p className="text-xs text-muted-foreground mt-1">{active ? sub : "No data"}</p>
      </CardContent>
    </Card>
  );
}
