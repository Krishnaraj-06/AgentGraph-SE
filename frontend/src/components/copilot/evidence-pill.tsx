"use client";

import React, { useEffect, useId, useRef, useState } from "react";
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
  Layers,
  ShieldCheck,
  Lightbulb,
} from "lucide-react";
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
          Evidence & Citations ({evidence.length})
        </span>
        {evidence.length > 3 && (
          <button
            type="button"
            onClick={() => setExpanded(!expanded)}
            aria-expanded={expanded}
            className="text-[11px] text-muted-foreground hover:text-foreground flex items-center gap-1 transition-colors rounded focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
          >
            {expanded ? "Collapse" : "View all"}
            {expanded ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
          </button>
        )}
      </div>

      <div className="flex flex-wrap gap-1.5">
        {(expanded ? evidence : evidence.slice(0, 3)).map((item, idx) => (
          <EvidenceChip
            key={`${item.type}-${item.id}-${idx}`}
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
  const containerRef = useRef<HTMLDivElement>(null);
  const detailId = useId();

  useEffect(() => {
    if (!showDetail) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setShowDetail(false);
    };
    const handlePointerDown = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setShowDetail(false);
      }
    };
    document.addEventListener("keydown", handleKeyDown);
    document.addEventListener("mousedown", handlePointerDown);
    return () => {
      document.removeEventListener("keydown", handleKeyDown);
      document.removeEventListener("mousedown", handlePointerDown);
    };
  }, [showDetail]);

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
      case "theme":
        return <Layers className="h-3 w-3 text-[#6d28d9] dark:text-[#c4b5fd]" />;
      case "health_check":
        return <ShieldCheck className="h-3 w-3 text-[#b45309] dark:text-[#fcd34d]" />;
      case "next_step":
        return <Lightbulb className="h-3 w-3 text-[#0f766e] dark:text-[#5eead4]" />;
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
      case "theme":
        return "bg-[#6d28d9]/10 hover:bg-[#6d28d9]/18 text-[#6d28d9] dark:text-[#c4b5fd] border-[#6d28d9]/25";
      case "health_check":
        return "bg-[#b45309]/10 hover:bg-[#b45309]/18 text-[#b45309] dark:text-[#fcd34d] border-[#b45309]/25";
      case "next_step":
        return "bg-[#0f766e]/10 hover:bg-[#0f766e]/18 text-[#0f766e] dark:text-[#5eead4] border-[#0f766e]/25";
      case "graph_node":
      case "graph_relationship":
        return "bg-primary/10 hover:bg-primary/20 text-primary border-primary/25";
      default:
        return "bg-muted hover:bg-accent text-foreground border-border";
    }
  };

  return (
    <div ref={containerRef} className="relative inline-block">
      <button
        type="button"
        onClick={() => setShowDetail(!showDetail)}
        aria-expanded={showDetail}
        aria-controls={showDetail ? detailId : undefined}
        className={cn(
          "inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-xs border font-medium transition-transform active:scale-[0.98] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary",
          getBgClass()
        )}
      >
        {getIcon()}
        <span className="max-w-[200px] truncate">{item.title}</span>
      </button>

      {showDetail && (
        <div
          id={detailId}
          role="region"
          aria-label={item.title}
          className="absolute left-0 top-full mt-1.5 z-50 w-72 origin-top-left rounded-lg border bg-popover p-3 text-popover-foreground shadow-lg"
        >
          <div className="flex items-start justify-between gap-2 mb-1.5">
            <span className="text-xs font-semibold flex items-center gap-1.5">
              {getIcon()}
              {item.title}
            </span>
            <button
              type="button"
              onClick={() => setShowDetail(false)}
              aria-label="Close citation details"
              className="text-muted-foreground hover:text-foreground text-xs rounded px-1 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary"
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
              Explore in Project Intelligence →
            </Link>
          )}
        </div>
      )}
    </div>
  );
}
