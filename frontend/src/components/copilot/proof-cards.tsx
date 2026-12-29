"use client";

import React, { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  AlertCircle,
  ArrowUpRight,
  Check,
  ChevronDown,
  ChevronUp,
  Copy,
  Eye,
  FileCode2,
  FolderGit2,
  GitCommit,
  GitPullRequest,
  Layers,
  ListChecks,
  Network,
  Search,
  ShieldAlert,
  Sparkles,
  Users,
  X,
} from "lucide-react";
import type { CopilotProofCard } from "@/lib/copilot-api";

interface ProofTypeStyle {
  label: string;
  accent: string;
  soft: string;
  icon: React.ComponentType<{ className?: string; style?: React.CSSProperties }>;
}

const PROOF_TYPE_STYLES: Record<CopilotProofCard["type"], ProofTypeStyle> = {
  commit: {
    label: "Commit",
    accent: "var(--theme-plum)",
    soft: "var(--theme-plum-soft)",
    icon: GitCommit,
  },
  pull_request: {
    label: "Pull Request",
    accent: "var(--theme-forest)",
    soft: "var(--theme-forest-soft)",
    icon: GitPullRequest,
  },
  issue: {
    label: "Issue",
    accent: "var(--theme-crimson)",
    soft: "var(--theme-crimson-soft)",
    icon: AlertCircle,
  },
  file: {
    label: "Source File",
    accent: "var(--theme-slate)",
    soft: "var(--theme-slate-soft)",
    icon: FileCode2,
  },
  developer: {
    label: "Contributor",
    accent: "var(--theme-cobalt)",
    soft: "var(--theme-cobalt-soft)",
    icon: Users,
  },
  theme: {
    label: "Feature Theme",
    accent: "var(--theme-teal)",
    soft: "var(--theme-teal-soft)",
    icon: Layers,
  },
  health_check: {
    label: "GitHub Health",
    accent: "var(--theme-amber)",
    soft: "var(--theme-amber-soft)",
    icon: ShieldAlert,
  },
  next_step: {
    label: "Next Step",
    accent: "var(--theme-indigo)",
    soft: "var(--theme-indigo-soft)",
    icon: ListChecks,
  },
  graph_node: {
    label: "Knowledge Graph",
    accent: "var(--theme-steel)",
    soft: "var(--theme-steel-soft)",
    icon: Network,
  },
  project: {
    label: "Repository",
    accent: "var(--theme-amber)",
    soft: "var(--theme-amber-soft)",
    icon: FolderGit2,
  },
};

function getStatusColors(status?: string | null): {
  bg: string;
  fg: string;
  border: string;
} {
  const s = (status || "").toLowerCase();
  if (
    s.includes("merged") ||
    s.includes("closed") ||
    s.includes("good") ||
    s.includes("active") ||
    s.includes("synced")
  ) {
    return {
      bg: "var(--theme-forest-soft)",
      fg: "var(--theme-forest)",
      border: "var(--theme-forest)",
    };
  }
  if (
    s.includes("open") ||
    s.includes("attention") ||
    s.includes("high") ||
    s.includes("danger") ||
    s.includes("failed")
  ) {
    return {
      bg: "var(--theme-crimson-soft)",
      fg: "var(--theme-crimson)",
      border: "var(--theme-crimson)",
    };
  }
  if (
    s.includes("unknown") ||
    s.includes("medium") ||
    s.includes("not synced") ||
    s.includes("unclassified")
  ) {
    return {
      bg: "var(--theme-amber-soft)",
      fg: "var(--theme-amber)",
      border: "var(--theme-amber)",
    };
  }
  return {
    bg: "var(--theme-cobalt-soft)",
    fg: "var(--theme-cobalt)",
    border: "var(--theme-cobalt)",
  };
}

export function ProofStatusBadge({ status }: { status?: string | null }) {
  if (!status) return null;
  const c = getStatusColors(status);
  return (
    <span
      className="inline-flex items-center px-2 py-0.5 rounded-full text-[10.5px] font-semibold leading-none whitespace-nowrap"
      style={{
        backgroundColor: c.bg,
        color: c.fg,
      }}
    >
      {status}
    </span>
  );
}

interface ProofCardsGridProps {
  proofs: CopilotProofCard[];
  selectedProofKey?: string | null;
  onInspect: (proof: CopilotProofCard) => void;
  onAskPrompt?: (prompt: string) => void;
}

export function ProofCardsGrid({
  proofs,
  selectedProofKey,
  onInspect,
}: ProofCardsGridProps) {
  const [expandedAll, setExpandedAll] = useState(false);

  if (!proofs || proofs.length === 0) return null;

  const INITIAL_VISIBLE = 2;
  const hasOverflow = proofs.length > INITIAL_VISIBLE;
  const visibleProofs = expandedAll ? proofs : proofs.slice(0, INITIAL_VISIBLE);

  return (
    <div className="mt-3 pt-3 border-t border-border/70">
      <div className="flex items-center justify-between gap-2 mb-2">
        <div className="flex items-center gap-2">
          <span className="text-[11px] font-semibold uppercase tracking-[0.06em] text-muted-foreground">
            Verified Repository Proofs
          </span>
          <span className="inline-flex items-center justify-center h-4 px-1.5 rounded-full text-[10px] font-semibold bg-secondary text-foreground">
            {proofs.length}
          </span>
        </div>
        {hasOverflow ? (
          <button
            type="button"
            onClick={() => setExpandedAll((v) => !v)}
            className="inline-flex items-center gap-1 text-[11px] font-medium text-primary hover:underline"
          >
            {expandedAll ? (
              <>
                <ChevronUp className="w-3 h-3" />
                <span>Show top {INITIAL_VISIBLE}</span>
              </>
            ) : (
              <>
                <ChevronDown className="w-3 h-3" />
                <span>Show all {proofs.length}</span>
              </>
            )}
          </button>
        ) : (
          <span className="text-[11px] text-muted-foreground hidden sm:inline">
            Click Inspect for files &amp; links
          </span>
        )}
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
        {visibleProofs.map((proof) => {
          const style = PROOF_TYPE_STYLES[proof.type] || PROOF_TYPE_STYLES.commit;
          const Icon = style.icon;
          const proofKey = `${proof.type}:${proof.id}`;
          const isSelected = selectedProofKey === proofKey;

          return (
            <article
              key={proofKey}
              className={`group rounded-xl border bg-card transition-all duration-150 flex flex-col justify-between overflow-hidden ${
                isSelected
                  ? "border-primary ring-1 ring-primary/30 shadow-sm"
                  : "border-border hover:border-foreground/25 hover:shadow-sm"
              }`}
              style={{
                borderLeftWidth: "3px",
                borderLeftColor: style.accent,
              }}
            >
              <div className="p-2.5">
                {/* Top strip: type pill + status + external link */}
                <div className="flex items-center justify-between gap-2 mb-1">
                  <div className="flex items-center gap-1.5 min-w-0">
                    <span
                      className="inline-flex items-center justify-center w-5 h-5 rounded-md shrink-0"
                      style={{
                        backgroundColor: style.soft,
                        color: style.accent,
                      }}
                    >
                      <Icon className="w-3 h-3" />
                    </span>
                    <span className="text-[10.5px] font-semibold uppercase tracking-[0.05em] text-muted-foreground truncate">
                      {style.label}
                    </span>
                    <ProofStatusBadge status={proof.status} />
                  </div>

                  {proof.url && (
                    <a
                      href={proof.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-0.5 text-[11px] font-medium text-primary hover:underline shrink-0"
                      title="Open original record on GitHub"
                    >
                      <span>GitHub</span>
                      <ArrowUpRight className="w-3 h-3" />
                    </a>
                  )}
                </div>

                {/* Title */}
                <h4 className="text-[12.5px] font-semibold text-foreground leading-snug line-clamp-1">
                  {proof.title}
                </h4>

                {/* Subtitle */}
                {proof.subtitle && (
                  <p className="text-[11px] text-muted-foreground mt-0.5 truncate">
                    {proof.subtitle}
                  </p>
                )}

                {/* Excerpt */}
                {proof.excerpt && (
                  <p className="text-[11.5px] text-foreground/80 mt-1 line-clamp-1 leading-relaxed">
                    {proof.excerpt}
                  </p>
                )}
              </div>

              {/* Bottom bar */}
              <div className="px-2.5 py-1.5 bg-secondary/45 border-t border-border/50 flex items-center justify-between gap-2">
                <span className="text-[11px] text-muted-foreground truncate">
                  {proof.files && proof.files.length > 0
                    ? `${proof.files.length} modified file${proof.files.length === 1 ? "" : "s"}`
                    : proof.type === "file"
                    ? "View file history"
                    : "Record verified"}
                </span>

                <button
                  type="button"
                  onClick={() => onInspect(proof)}
                  className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[11px] font-medium transition-colors ${
                    isSelected
                      ? "bg-primary text-primary-foreground"
                      : "bg-card border border-border text-foreground hover:bg-secondary"
                  }`}
                >
                  <Eye className="w-3 h-3" />
                  <span>{isSelected ? "Inspecting" : "Inspect"}</span>
                </button>
              </div>
            </article>
          );
        })}
      </div>
    </div>
  );
}

interface ProofInspectorDrawerProps {
  proof: CopilotProofCard | null;
  projectName?: string | null;
  workspaceSlug?: string;
  projectId?: string;
  onClose: () => void;
  onAskPrompt: (prompt: string) => void;
}

export function ProofInspectorDrawer({
  proof,
  projectName,
  workspaceSlug,
  projectId,
  onClose,
  onAskPrompt,
}: ProofInspectorDrawerProps) {
  const [fileFilter, setFileFilter] = useState("");
  const [copiedId, setCopiedId] = useState(false);

  useEffect(() => {
    setFileFilter("");
    setCopiedId(false);
  }, [proof?.id, proof?.type]);

  useEffect(() => {
    if (!proof) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [proof, onClose]);

  const filteredFiles = useMemo(() => {
    if (!proof?.files) return [];
    const q = fileFilter.trim().toLowerCase();
    if (!q) return proof.files;
    return proof.files.filter((f) => f.toLowerCase().includes(q));
  }, [proof, fileFilter]);

  if (!proof) return null;

  const style = PROOF_TYPE_STYLES[proof.type] || PROOF_TYPE_STYLES.commit;
  const Icon = style.icon;

  const copyIdentifier = () => {
    navigator.clipboard.writeText(proof.id);
    setCopiedId(true);
    setTimeout(() => setCopiedId(false), 1800);
  };

  const suggestedFollowUpPrompt = (() => {
    switch (proof.type) {
      case "pull_request":
        return `What commits and files were included in PR #${proof.id}, and who reviewed it?`;
      case "issue":
        return `Tell me everything synced about issue ${proof.id} and any linked PRs or commits.`;
      case "commit":
        return `Explain commit ${proof.id.slice(0, 7)} and which files or issues it relates to.`;
      case "file":
        return `Who modified ${proof.id} and what changed in it over time?`;
      case "developer":
        return `What features and files has ${proof.title} worked on?`;
      case "health_check":
        return `How can we fix the "${proof.title}" check and what is the evidence?`;
      case "next_step":
        return `Explain the evidence behind "${proof.title}" and what we should do first.`;
      case "project":
        return `Give me an executive overview and top next steps for ${proof.title}.`;
      default:
        return `Explain everything known about "${proof.title}".`;
    }
  })();

  const metaEntries = Object.entries(proof.meta || {}).filter(([, val]) => {
    if (val === null || val === undefined || val === "") return false;
    if (Array.isArray(val) && val.length === 0) return false;
    return true;
  });

  return (
    <aside
      aria-label="Proof Inspector"
      className="rounded-xl border border-border bg-card flex flex-col h-full overflow-hidden shadow-sm"
    >
      {/* Header */}
      <div
        className="px-4 py-3 border-b border-border flex items-start justify-between gap-2 bg-secondary/30"
        style={{
          borderTopWidth: "3px",
          borderTopColor: style.accent,
        }}
      >
        <div className="min-w-0">
          <div className="flex items-center gap-1.5 flex-wrap mb-1">
            <span
              className="inline-flex items-center justify-center w-5 h-5 rounded-md"
              style={{ backgroundColor: style.soft, color: style.accent }}
            >
              <Icon className="w-3 h-3" />
            </span>
            <span className="text-[11px] font-semibold uppercase tracking-[0.05em] text-muted-foreground">
              {style.label}
            </span>
            <ProofStatusBadge status={proof.status} />
          </div>
          {projectName && (
            <p className="text-[11px] text-muted-foreground truncate">
              {projectName}
            </p>
          )}
        </div>

        <button
          type="button"
          onClick={onClose}
          aria-label="Close proof inspector"
          className="p-1.5 rounded-lg text-muted-foreground hover:text-foreground hover:bg-secondary transition-colors shrink-0"
        >
          <X className="w-4 h-4" />
        </button>
      </div>

      {/* Scrollable Body */}
      <div className="flex-1 overflow-y-auto p-4 space-y-4">
        <div>
          <h3 className="text-[14px] font-semibold text-foreground leading-snug">
            {proof.title}
          </h3>
          {proof.subtitle && (
            <p className="text-[12px] text-muted-foreground mt-1">
              {proof.subtitle}
            </p>
          )}
          <div className="mt-2 flex items-center gap-1.5">
            <code className="px-2 py-0.5 rounded bg-secondary text-[11px] font-mono text-foreground/85 truncate max-w-[200px]">
              {proof.id}
            </code>
            <button
              type="button"
              onClick={copyIdentifier}
              className="inline-flex items-center gap-1 px-2 py-0.5 rounded border border-border text-[10.5px] text-muted-foreground hover:text-foreground hover:bg-secondary transition-colors"
            >
              {copiedId ? (
                <>
                  <Check className="w-3 h-3 text-emerald-600" />
                  <span>Copied</span>
                </>
              ) : (
                <>
                  <Copy className="w-3 h-3" />
                  <span>Copy ID</span>
                </>
              )}
            </button>
          </div>
        </div>

        {proof.excerpt && (
          <div className="rounded-lg border border-border/80 bg-secondary/25 p-3">
            <p className="text-[10.5px] font-semibold uppercase tracking-[0.06em] text-muted-foreground mb-1">
              Details &amp; Context
            </p>
            <p className="text-[12.5px] text-foreground/90 whitespace-pre-wrap leading-relaxed">
              {proof.excerpt}
            </p>
          </div>
        )}

        {metaEntries.length > 0 && (
          <div>
            <p className="text-[10.5px] font-semibold uppercase tracking-[0.06em] text-muted-foreground mb-2">
              Metadata
            </p>
            <div className="space-y-1.5">
              {metaEntries.map(([key, val]) => {
                const label = key.replace(/_/g, " ");
                const displayVal = Array.isArray(val)
                  ? val.map(String).join(", ")
                  : String(val);
                return (
                  <div
                    key={key}
                    className="flex items-start justify-between gap-2 px-2.5 py-1.5 rounded-lg bg-secondary/35 text-[12px]"
                  >
                    <span className="text-muted-foreground capitalize shrink-0">
                      {label}
                    </span>
                    <span className="font-medium text-foreground text-right break-words">
                      {displayVal}
                    </span>
                  </div>
                );
              })}
            </div>
          </div>
        )}

        {proof.files && proof.files.length > 0 && (
          <div>
            <div className="flex items-center justify-between gap-2 mb-2">
              <p className="text-[10.5px] font-semibold uppercase tracking-[0.06em] text-muted-foreground">
                Referenced Files ({proof.files.length})
              </p>
            </div>

            {proof.files.length > 4 && (
              <div className="relative mb-2">
                <Search className="w-3.5 h-3.5 text-muted-foreground absolute left-2.5 top-1/2 -translate-y-1/2" />
                <input
                  type="text"
                  value={fileFilter}
                  onChange={(e) => setFileFilter(e.target.value)}
                  placeholder="Filter file paths..."
                  className="w-full h-8 pl-8 pr-2.5 rounded-lg border border-border bg-background text-[12px] text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                />
              </div>
            )}

            <div className="space-y-1.5 max-h-[260px] overflow-y-auto pr-0.5">
              {filteredFiles.map((filePath) => (
                <div
                  key={filePath}
                  className="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg border border-border/70 bg-background hover:border-border transition-colors"
                >
                  <span
                    className="font-mono text-[11px] text-foreground/90 truncate"
                    title={filePath}
                  >
                    {filePath}
                  </span>
                  <button
                    type="button"
                    onClick={() =>
                      onAskPrompt(`Who modified ${filePath} and what changed in it?`)
                    }
                    className="shrink-0 text-[10.5px] font-medium text-primary hover:underline"
                    title="Ask Copilot about this file"
                  >
                    Ask
                  </button>
                </div>
              ))}
              {filteredFiles.length === 0 && (
                <p className="text-[12px] text-muted-foreground py-2">
                  No file paths match &ldquo;{fileFilter}&rdquo;.
                </p>
              )}
            </div>
          </div>
        )}
      </div>

      {/* Footer Actions */}
      <div className="p-3 border-t border-border bg-secondary/20 space-y-2">
        <button
          type="button"
          onClick={() => onAskPrompt(suggestedFollowUpPrompt)}
          className="w-full h-8 px-3 rounded-lg bg-primary text-primary-foreground text-[12px] font-medium inline-flex items-center justify-center gap-1.5 hover:opacity-95 transition-opacity"
        >
          <Sparkles className="w-3.5 h-3.5" />
          <span>Deep-dive in Copilot</span>
        </button>

        {workspaceSlug && projectId && (
          <Link
            href={`/${workspaceSlug}/graph?project=${projectId}&tab=graph`}
            className="w-full h-8 px-3 rounded-lg border border-border bg-card text-foreground text-[12px] font-medium inline-flex items-center justify-center gap-1.5 hover:bg-secondary transition-colors"
          >
            <Network className="w-3.5 h-3.5 text-primary" />
            <span>Open Graph Explorer</span>
          </Link>
        )}

        {proof.url && (
          <a
            href={proof.url}
            target="_blank"
            rel="noopener noreferrer"
            className="w-full h-8 px-3 rounded-lg border border-border bg-card text-foreground text-[12px] font-medium inline-flex items-center justify-center gap-1.5 hover:bg-secondary transition-colors"
          >
            <span>Open Original on GitHub</span>
            <ArrowUpRight className="w-3.5 h-3.5" />
          </a>
        )}
      </div>
    </aside>
  );
}
