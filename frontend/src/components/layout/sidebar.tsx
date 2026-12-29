"use client";

import { useEffect } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { motion } from "framer-motion";
import {
  FolderKanban,
  GitBranch,
  LayoutDashboard,
  MessageSquareCode,
  Settings,
  Zap,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { overviewApi } from "@/lib/overview-api";
import { projectsApi } from "@/lib/projects-api";
import { copilotApi } from "@/lib/copilot-api";
import { graphApi } from "@/lib/graph-api";
import { githubApi } from "@/lib/github-api";
import { jiraApi } from "@/lib/jira-api";
import { useAuthStore } from "@/lib/store";

interface SidebarProps {
  workspaceSlug: string;
}

const navSections = [
  {
    group: "Workspace",
    items: [
      { label: "Overview", icon: LayoutDashboard, href: "overview" },
      { label: "Projects", icon: FolderKanban, href: "projects" },
    ],
  },
  {
    group: "Intelligence",
    items: [
      { label: "Knowledge Graph", icon: GitBranch, href: "graph" },
      { label: "AI Copilot", icon: MessageSquareCode, href: "copilot" },
    ],
  },
  {
    group: "System",
    items: [{ label: "Settings", icon: Settings, href: "settings" }],
  },
];

export function Sidebar({ workspaceSlug }: SidebarProps) {
  const pathname = usePathname();
  const router = useRouter();
  const queryClient = useQueryClient();
  const selectedProjectId = useAuthStore((s) => s.selectedProjectId);

  const { data: projects = [] } = useQuery({
    queryKey: ["projects", workspaceSlug],
    queryFn: () => projectsApi.list(workspaceSlug),
  });

  useEffect(() => {
    navSections.flatMap((s) => s.items).forEach((item) => {
      router.prefetch(`/${workspaceSlug}/${item.href}`);
    });

    queryClient.prefetchQuery({
      queryKey: ["overview", workspaceSlug],
      queryFn: () => overviewApi.getStats(workspaceSlug),
    });
    queryClient.prefetchQuery({
      queryKey: ["projects", workspaceSlug],
      queryFn: () => projectsApi.list(workspaceSlug),
    });
    queryClient.prefetchQuery({
      queryKey: ["copilot-context", workspaceSlug],
      queryFn: () => copilotApi.getContext(workspaceSlug),
    });
  }, [workspaceSlug, router, queryClient]);

  useEffect(() => {
    if (!selectedProjectId) return;
    queryClient.prefetchQuery({
      queryKey: ["graph-overview", workspaceSlug, selectedProjectId],
      queryFn: () => graphApi.getProjectOverview(workspaceSlug, selectedProjectId),
    });
    queryClient.prefetchQuery({
      queryKey: ["graph", workspaceSlug, selectedProjectId],
      queryFn: () => graphApi.getGraph(workspaceSlug, selectedProjectId),
    });
  }, [workspaceSlug, selectedProjectId, queryClient]);

  const handlePrefetchTab = (href: string) => {
    router.prefetch(`/${workspaceSlug}/${href}`);
    if (href === "overview") {
      queryClient.prefetchQuery({
        queryKey: ["overview", workspaceSlug],
        queryFn: () => overviewApi.getStats(workspaceSlug),
      });
    } else if (href === "graph" && selectedProjectId) {
      queryClient.prefetchQuery({
        queryKey: ["graph-overview", workspaceSlug, selectedProjectId],
        queryFn: () => graphApi.getProjectOverview(workspaceSlug, selectedProjectId),
      });
      queryClient.prefetchQuery({
        queryKey: ["graph", workspaceSlug, selectedProjectId],
        queryFn: () => graphApi.getGraph(workspaceSlug, selectedProjectId),
      });
    } else if (href === "copilot") {
      queryClient.prefetchQuery({
        queryKey: ["copilot-context", workspaceSlug],
        queryFn: () => copilotApi.getContext(workspaceSlug),
      });
    } else if (href === "projects") {
      queryClient.prefetchQuery({
        queryKey: ["projects", workspaceSlug],
        queryFn: () => projectsApi.list(workspaceSlug),
      });
    } else if (href === "settings") {
      queryClient.prefetchQuery({
        queryKey: ["github-status", workspaceSlug],
        queryFn: () => githubApi.status(workspaceSlug),
      });
      queryClient.prefetchQuery({
        queryKey: ["jira-status", workspaceSlug],
        queryFn: () => jiraApi.status(workspaceSlug),
      });
    }
  };

  const activeProject = projects.find((p) => p.id === selectedProjectId);

  return (
    <aside className="hidden md:flex h-screen w-56 shrink-0 flex-col border-r border-border/80 bg-card">
      <div className="flex h-12 items-center gap-2 border-b border-border/80 px-3.5">
        <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-primary shadow-xs">
          <Zap className="h-3.5 w-3.5 text-primary-foreground" />
        </div>
        <span className="font-semibold tracking-tight text-sm text-foreground">
          AgentGraph
        </span>
        <span className="ml-auto rounded-full bg-primary/10 px-2 py-0.5 text-[10px] font-semibold text-primary">
          SE
        </span>
      </div>

      <nav className="flex-1 overflow-y-auto px-2.5 py-3 space-y-4">
        {navSections.map((sec) => (
          <div key={sec.group}>
            <span className="px-2.5 text-[10px] font-semibold uppercase tracking-[0.08em] text-muted-foreground block mb-1.5">
              {sec.group}
            </span>
            <div className="space-y-0.5">
              {sec.items.map((item) => {
                const href = `/${workspaceSlug}/${item.href}`;
                const active = pathname.startsWith(href);
                return (
                  <Link
                    key={item.href}
                    href={href}
                    onMouseEnter={() => handlePrefetchTab(item.href)}
                    onFocus={() => handlePrefetchTab(item.href)}
                  >
                    <span
                      className={cn(
                        "relative flex items-center gap-2.5 rounded-xl px-2.5 py-2 text-[13px] font-medium transition-colors",
                        active
                          ? "text-primary"
                          : "text-muted-foreground hover:text-foreground hover:bg-accent/70"
                      )}
                    >
                      {active && (
                        <motion.span
                          layoutId="sidebar-active"
                          className="absolute inset-0 rounded-xl bg-primary/10 border border-primary/20"
                          transition={{ type: "spring", stiffness: 420, damping: 36 }}
                        />
                      )}
                      <item.icon className="h-4 w-4 shrink-0 relative z-10" />
                      <span className="relative z-10 flex-1 truncate">{item.label}</span>
                      {item.href === "projects" && projects.length > 0 && (
                        <span className="relative z-10 rounded-full bg-secondary px-1.5 py-0.5 text-[10px] font-mono font-semibold text-foreground/80">
                          {projects.length}
                        </span>
                      )}
                    </span>
                  </Link>
                );
              })}
            </div>
          </div>
        ))}
      </nav>

      <div className="border-t border-border/80 p-2.5 space-y-2">
        {activeProject && (
          <div className="rounded-xl border border-border/75 bg-secondary/35 px-2.5 py-2">
            <span className="block text-[9.5px] font-semibold uppercase tracking-[0.07em] text-muted-foreground">
              Focused Repo
            </span>
            <span className="block text-[11.5px] font-semibold text-foreground truncate mt-0.5">
              {activeProject.name}
            </span>
          </div>
        )}

        <div className="flex items-center gap-2 rounded-xl bg-secondary/50 px-2.5 py-2">
          <div className="h-6 w-6 rounded-md bg-primary/15 flex items-center justify-center text-[10px] font-bold text-primary uppercase shrink-0">
            {workspaceSlug[0]}
          </div>
          <span className="text-xs font-medium text-foreground/85 truncate">
            {workspaceSlug}
          </span>
        </div>
      </div>
    </aside>
  );
}
