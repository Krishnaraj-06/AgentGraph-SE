"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { FolderKanban, LogOut, Sparkles, User } from "lucide-react";
import { Button } from "@/components/ui/button";
import { ThemeToggle } from "@/components/landing/theme-toggle";
import { useAuthStore } from "@/lib/store";
import { authApi } from "@/lib/auth-api";
import { projectsApi } from "@/lib/projects-api";
import { getInitials } from "@/lib/utils";

interface HeaderProps {
  workspaceSlug?: string;
  title?: string;
}

const ROUTE_TITLES: Record<string, string> = {
  overview: "Workspace Overview",
  projects: "Repositories & Sync",
  graph: "Knowledge Graph & Insights",
  copilot: "AI Engineering Copilot",
  settings: "Workspace Settings",
};

export function Header({ workspaceSlug, title = "AgentGraph-SE" }: HeaderProps) {
  const router = useRouter();
  const pathname = usePathname();
  const { user, clear, selectedProjectId, setSelectedProjectId } = useAuthStore();

  const { data: projects = [] } = useQuery({
    queryKey: ["projects", workspaceSlug],
    queryFn: () => (workspaceSlug ? projectsApi.list(workspaceSlug) : Promise.resolve([])),
    enabled: Boolean(workspaceSlug),
  });

  const segment = pathname?.split("/").filter(Boolean)[1] || "overview";
  const pageTitle = ROUTE_TITLES[segment] || title;
  const onCopilot = segment === "copilot";

  const handleLogout = () => {
    authApi.logout();
    clear();
    router.push("/login");
  };

  return (
    <header className="flex h-12 shrink-0 items-center justify-between gap-3 border-b border-border/80 bg-card px-4 sm:px-5">
      <div className="flex items-center gap-3 min-w-0">
        <h1 className="text-[13.5px] font-semibold text-foreground truncate">
          {pageTitle}
        </h1>

        {workspaceSlug && projects.length > 0 && (
          <div className="hidden sm:flex items-center gap-1.5 rounded-lg border border-border/80 bg-secondary/45 px-2.5 py-1">
            <FolderKanban className="h-3 w-3 text-primary shrink-0" />
            <label htmlFor="global-header-project-select" className="sr-only">
              Active Project
            </label>
            <select
              id="global-header-project-select"
              value={selectedProjectId || ""}
              onChange={(e) => setSelectedProjectId(e.target.value || null)}
              className="bg-transparent text-[11.5px] font-medium text-foreground focus:outline-none cursor-pointer max-w-[170px] truncate"
            >
              <option value="">All Projects ({projects.length})</option>
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </div>
        )}
      </div>

      <div className="flex items-center gap-2 shrink-0">
        {workspaceSlug && !onCopilot && (
          <Link
            href={`/${workspaceSlug}/copilot${selectedProjectId ? `?project=${selectedProjectId}` : ""}`}
            className="hidden sm:inline-flex items-center gap-1.5 rounded-lg border border-primary/25 bg-primary/8 hover:bg-primary/15 px-2.5 py-1 text-[11.5px] font-semibold text-primary transition-colors"
          >
            <Sparkles className="h-3 w-3" />
            <span>Ask Copilot</span>
          </Link>
        )}

        <ThemeToggle compact />

        <div className="flex items-center gap-2 pl-1">
          <div className="h-7 w-7 rounded-full bg-primary/15 flex items-center justify-center text-[11px] font-semibold text-primary">
            {user ? getInitials(user.full_name) : <User className="h-3.5 w-3.5" />}
          </div>
          <span className="text-xs font-medium text-foreground hidden md:block max-w-[130px] truncate">
            {user?.full_name}
          </span>
        </div>

        <Button
          variant="ghost"
          size="icon"
          className="h-8 w-8 text-muted-foreground hover:text-foreground"
          onClick={handleLogout}
          aria-label="Sign out"
        >
          <LogOut className="h-3.5 w-3.5" />
        </Button>
      </div>
    </header>
  );
}
