"use client";

import React, { useState } from "react";
import Link from "next/link";
import {
  GitCommit,
  GitPullRequest,
  CheckCircle2,
  FileCode2,
  UserRound,
  Network,
  Share2,
  FolderKanban,
  ChevronDown,
  ChevronUp,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import type { CopilotEvidence } from "@/lib/copilot-api";

interface EvidencePillProps {
  evidence: CopilotEvidence[];
  workspaceSlug: string;
  projectId?: string | null;
}

export function EvidenceBar({ evidence, workspaceSlug, projectId }: EvidencePillProps) {
  const [expanded, setExpanded] = useState(false);

  if (!evidence || evidence.length === 0) return null;

  return (
    <div className="mt-3 pt-2.5 border-t border-border/50">
      <div className="flex items-center justify-between gap-2 mb-2">
        <span className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground flex items-center gap-1.5">
          <Share2 className="h-3 w-3 text-primary" />
          Evidence & Graph Citations ({evidence.length})
        </span>
        <button
          onClick={() => setExpanded(!expanded)}
          className="text-[11px] text-muted-foreground hover:text-foreground flex items-center gap-1 transition-colors"
        >
          {expanded ? "Collapse" : "View all"}
          {expanded ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
        </button>
      </div>

      <div className="flex flex-wrap gap-1.5">
        {(expanded ? evidence : evidence.slice(0, 3)).map((item, idx) => (
          <EvidenceChip
            key={idx}
            item={item}
            workspaceSlug={workspaceSlug}
            projectId={projectId}
          />
        ))}
      </div>
    </div>
  );
}

function EvidenceChip({
  item,
  workspaceSlug,
  projectId,
}: {
  item: CopilotEvidence;
  workspaceSlug: string;
  projectId?: string | null;
}) {
  const [showDetail, setShowDetail] = useState(false);

  const getIcon = () => {
    switch (item.type) {
      case "commit":
        return <GitCommit className="h-3 w-3 text-[#4b3fa8] dark:text-[#988ef0]" />;
      case "pull_request":
        return <GitPullRequest className="h-3 w-3 text-[#166534] dark:text-[#4ade80]" />;
      case "issue":
        return <CheckCircle2 className="h-3 w-3 text-[#b8432f] dark:text-[#f88e79]" />;
      case "file":
        return <FileCode2 className="h-3 w-3 text-[#0e6e7d] dark:text-[#5cc8d9]" />;
      case "developer":
        return <UserRound className="h-3 w-3 text-[#1a48ba] dark:text-[#7da3fa]" />;
      case "graph_node":
      case "graph_relationship":
        return <Network className="h-3 w-3 text-primary" />;
      default:
        return <FolderKanban className="h-3 w-3 text-muted-foreground" />;
    }
  };

  const getBgClass = () => {
    switch (item.type) {
      case "commit":
        return "bg-[#4b3fa8]/10 hover:bg-[#4b3fa8]/18 text-[#4b3fa8] dark:text-[#a89ff5] border-[#4b3fa8]/25";
      case "pull_request":
        return "bg-[#166534]/10 hover:bg-[#166534]/18 text-[#166534] dark:text-[#6ee7b7] border-[#166534]/25";
      case "issue":
        return "bg-[#b8432f]/10 hover:bg-[#b8432f]/18 text-[#b8432f] dark:text-[#fca5a5] border-[#b8432f]/25";
      case "file":
        return "bg-[#0e6e7d]/10 hover:bg-[#0e6e7d]/18 text-[#0e6e7d] dark:text-[#67e8f9] border-[#0e6e7d]/25";
      case "developer":
        return "bg-[#1a48ba]/10 hover:bg-[#1a48ba]/18 text-[#1a48ba] dark:text-[#93b4fc] border-[#1a48ba]/25";
      case "graph_node":
      case "graph_relationship":
        return "bg-primary/10 hover:bg-primary/20 text-primary border-primary/25";
      default:
        return "bg-muted hover:bg-accent text-foreground border-border";
    }
  };

  return (
    <div className="relative inline-block">
      <button
        onClick={() => setShowDetail(!showDetail)}
        className={cn(
          "inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-xs border font-medium transition-colors",
          getBgClass()
        )}
      >
        {getIcon()}
        <span className="max-w-[200px] truncate">{item.title}</span>
      </button>

      {showDetail && (
        <div className="absolute left-0 top-full mt-1.5 z-50 w-72 rounded-lg border bg-popover p-3 text-popover-foreground shadow-lg animate-in fade-in-50 zoom-in-95">
          <div className="flex items-start justify-between gap-2 mb-1.5">
            <span className="text-xs font-semibold flex items-center gap-1.5">
              {getIcon()}
              {item.title}
            </span>
            <button
              onClick={() => setShowDetail(false)}
              className="text-muted-foreground hover:text-foreground text-xs"
            >
              ✕
            </button>
          </div>
          {item.detail && (
            <p className="text-xs text-muted-foreground leading-relaxed mb-2.5">
              {item.detail}
            </p>
          )}

          {projectId && (
            <Link
              href={`/${workspaceSlug}/graph?project=${projectId}`}
              className="inline-flex items-center gap-1 text-[11px] font-medium text-primary hover:underline"
            >
              Explore in Knowledge Graph →
            </Link>
          )}
        </div>
      )}
    </div>
  );
}

