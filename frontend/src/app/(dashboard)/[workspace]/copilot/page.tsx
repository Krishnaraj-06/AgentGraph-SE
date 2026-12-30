"use client";

import { use, useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import {
  AlertTriangle,
  Bookmark,
  BookmarkCheck,
  Check,
  CheckCircle2,
  ChevronRight,
  CircleDot,
  Compass,
  Copy,
  Download,
  ExternalLink,
  FolderGit2,
  FolderKanban,
  GitCommit,
  HelpCircle,
  History,
  Info,
  Lightbulb,
  MessageSquareCode,
  Network,
  RotateCcw,
  Send,
  ShieldAlert,
  ShieldCheck,
  Smile,
  Sparkles,
  Trash2,
  Users,
  X,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Alert } from "@/components/ui/alert";
import { cn, formatRelativeTime } from "@/lib/utils";
import { projectsApi } from "@/lib/projects-api";
import { useAuthStore } from "@/lib/store";
import {
  copilotApi,
  type ChatMessage,
  type CopilotChatResponse,
  type CopilotEvidence,
  type CopilotExecuteActionRequest,
  type CopilotExecuteActionResponse,
  type CopilotKeyFact,
  type CopilotPendingAction,
  type CopilotProjectContext,
  type CopilotProofCard,
} from "@/lib/copilot-api";
import { MarkdownContent } from "@/components/copilot/markdown-content";
import { EvidenceBar } from "@/components/copilot/evidence-pill";
import { PendingActionCard } from "@/components/copilot/pending-action-card";
import {
  ProofCardsGrid,
  ProofInspectorDrawer,
} from "@/components/copilot/proof-cards";

interface Props {
  params: Promise<{ workspace: string }>;
}

type VerdictTone = "positive" | "warning" | "danger" | "info" | "neutral";

interface DisplayMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  verdictBadge?: string | null;
  verdictTone?: VerdictTone;
  verdictTitle?: string | null;
  verbalAnswer?: string | null;
  keyFacts?: CopilotKeyFact[];
  proofs?: CopilotProofCard[];
  pendingAction?: CopilotPendingAction | null;
  actionStatus?: "pending" | "executed" | "dismissed";
  actionResult?: CopilotExecuteActionResponse | null;
  projectLabel?: string;
  evidence?: CopilotEvidence[];
  suggestedFollowups?: string[];
  graphAvailable?: boolean;
  graphNodesCount?: number;
  graphRelationshipsCount?: number;
  timestamp: string;
}

interface PinnedFinding {
  id: string;
  messageId: string;
  projectId: string;
  projectLabel: string;
  question: string;
  verdictBadge?: string | null;
  verdictTone?: VerdictTone;
  verdictTitle: string;
  verbalAnswer: string;
  keyFacts: CopilotKeyFact[];
  proofs: CopilotProofCard[];
  pinnedAt: string;
}

function getVerdictStyle(tone?: VerdictTone) {
  switch (tone) {
    case "positive":
      return {
        bg: "var(--theme-forest-soft)",
        fg: "var(--theme-forest)",
        accent: "var(--theme-forest)",
        Icon: CheckCircle2,
      };
    case "warning":
      return {
        bg: "var(--theme-amber-soft)",
        fg: "var(--theme-amber)",
        accent: "var(--theme-amber)",
        Icon: AlertTriangle,
      };
    case "danger":
      return {
        bg: "var(--theme-crimson-soft)",
        fg: "var(--theme-crimson)",
        accent: "var(--theme-crimson)",
        Icon: ShieldAlert,
      };
    case "neutral":
      return {
        bg: "var(--theme-slate-soft)",
        fg: "var(--theme-slate)",
        accent: "var(--theme-slate)",
        Icon: HelpCircle,
      };
    case "info":
    default:
      return {
        bg: "var(--theme-cobalt-soft)",
        fg: "var(--theme-cobalt)",
        accent: "var(--theme-cobalt)",
        Icon: Info,
      };
  }
}

function getFactToneStyle(tone?: CopilotKeyFact["tone"]) {
  switch (tone) {
    case "positive":
      return { bg: "var(--theme-forest-soft)", fg: "var(--theme-forest)" };
    case "warning":
      return { bg: "var(--theme-amber-soft)", fg: "var(--theme-amber)" };
    case "danger":
      return { bg: "var(--theme-crimson-soft)", fg: "var(--theme-crimson)" };
    case "info":
      return { bg: "var(--theme-cobalt-soft)", fg: "var(--theme-cobalt)" };
    default:
      return null;
  }
}

function downloadMarkdownFile(filename: string, content: string) {
  const blob = new Blob([content], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

const AVATAR_ACCENTS = [
  { bg: "var(--theme-cobalt-soft)", fg: "var(--theme-cobalt)" },
  { bg: "var(--theme-teal-soft)", fg: "var(--theme-teal)" },
  { bg: "var(--theme-indigo-soft)", fg: "var(--theme-indigo)" },
  { bg: "var(--theme-forest-soft)", fg: "var(--theme-forest)" },
];

export default function CopilotPage({ params }: Props) {
  const { workspace } = use(params);
  const queryClient = useQueryClient();
  const searchParams = useSearchParams();
  const initialProjectId = searchParams.get("project");
  const lastInitialProjectRef = useRef<string | null>(null);
  const shouldReduceMotion = useReducedMotion();

  const [selectedProjectId, setSelectedProjectId] = useState<string>("");
  const { selectedProjectId: storeProjectId, setSelectedProjectId: setStoreProjectId } =
    useAuthStore();

  const { data: projects = [], error: projectsErr } = useQuery({
    queryKey: ["projects", workspace],
    queryFn: () => projectsApi.list(workspace),
  });

  const { data: contextList = [] } = useQuery({
    queryKey: ["copilot-context", workspace],
    queryFn: () => copilotApi.getContext(workspace).catch(() => [] as CopilotProjectContext[]),
  });

  const projectContexts = useMemo(() => {
    const ctxMap: Record<string, CopilotProjectContext> = {};
    for (const ctx of contextList) {
      ctxMap[ctx.project_id] = ctx;
    }
    return ctxMap;
  }, [contextList]);

  const [messages, setMessages] = useState<DisplayMessage[]>([]);
  const [pinnedFindings, setPinnedFindings] = useState<PinnedFinding[]>([]);
  const [pinsDrawerOpen, setPinsDrawerOpen] = useState(false);
  const [inspectedProof, setInspectedProof] = useState<CopilotProofCard | null>(null);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const bottomRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (projectsErr) {
      setError("Could not load projects for this workspace.");
    }
  }, [projectsErr]);

  useEffect(() => {
    if (!pinsDrawerOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setPinsDrawerOpen(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [pinsDrawerOpen]);

  useEffect(() => {
    if (projects.length === 0) return;

    let chosenId = "";
    if (
      initialProjectId &&
      initialProjectId !== lastInitialProjectRef.current &&
      projects.some((p) => p.id === initialProjectId)
    ) {
      lastInitialProjectRef.current = initialProjectId;
      chosenId = initialProjectId;
    } else if (selectedProjectId && projects.some((p) => p.id === selectedProjectId)) {
      chosenId = selectedProjectId;
    } else if (storeProjectId && projects.some((p) => p.id === storeProjectId)) {
      chosenId = storeProjectId;
    } else {
      const projectWithGraph = projects.find((p) => projectContexts[p.id]?.graph_available);
      const projectWithSync = projects.find((p) => p.synced_at !== null);
      chosenId = projectWithGraph?.id ?? projectWithSync?.id ?? projects[0]?.id ?? "";
    }

    if (chosenId && chosenId !== selectedProjectId) {
      setSelectedProjectId(chosenId);
      setStoreProjectId(chosenId);
    }
  }, [projects, projectContexts, initialProjectId, storeProjectId, selectedProjectId, setStoreProjectId]);

  useEffect(() => {
    if (!workspace) return;
    try {
      const storageKey = `agentgraph_copilot_chat_${workspace}_${selectedProjectId || "all"}`;
      const saved = sessionStorage.getItem(storageKey);
      setMessages(saved ? JSON.parse(saved) : []);
      setInspectedProof(null);
    } catch {
      // Ignore storage errors
    }
  }, [workspace, selectedProjectId]);

  useEffect(() => {
    if (!workspace || messages.length === 0) return;
    try {
      const storageKey = `agentgraph_copilot_chat_${workspace}_${selectedProjectId || "all"}`;
      sessionStorage.setItem(storageKey, JSON.stringify(messages));
    } catch {
      // Ignore storage errors
    }
  }, [workspace, selectedProjectId, messages]);

  useEffect(() => {
    if (!workspace) return;
    try {
      const pinKey = `agentgraph_copilot_pins_${workspace}`;
      const saved = sessionStorage.getItem(pinKey);
      setPinnedFindings(saved ? JSON.parse(saved) : []);
    } catch {
      // Ignore storage errors
    }
  }, [workspace]);

  const persistPins = useCallback(
    (next: PinnedFinding[]) => {
      setPinnedFindings(next);
      if (!workspace) return;
      try {
        sessionStorage.setItem(`agentgraph_copilot_pins_${workspace}`, JSON.stringify(next));
      } catch {
        // Ignore storage errors
      }
    },
    [workspace]
  );

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: shouldReduceMotion ? "auto" : "smooth" });
  }, [messages, loading, shouldReduceMotion]);

  const selectedProject = useMemo(
    () => projects.find((p) => p.id === selectedProjectId),
    [projects, selectedProjectId]
  );

  const activeContext = useMemo(
    () => (selectedProjectId ? projectContexts[selectedProjectId] : null),
    [projectContexts, selectedProjectId]
  );

  const workspaceTotals = useMemo(() => {
    const vals = Object.values(projectContexts);
    const totalCommits = vals.reduce((s, c) => s + c.total_commits, 0);
    const totalPrs = vals.reduce((s, c) => s + c.total_pull_requests, 0);
    const totalIssues = vals.reduce((s, c) => s + c.total_issues, 0);
    const people = new Set<string>();
    vals.forEach((c) => c.top_contributors.forEach((n) => people.add(n)));
    return {
      commits: totalCommits,
      prs: totalPrs,
      issues: totalIssues,
      contributors: Array.from(people),
    };
  }, [projectContexts]);

  const sendMessage = async (text: string) => {
    const trimmed = text.trim();
    if (!trimmed || loading) return;

    setError(null);
    const userDisplayMsg: DisplayMessage = {
      id: `user-${Date.now()}`,
      role: "user",
      content: trimmed,
      timestamp: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
    };

    setMessages((prev) => [...prev, userDisplayMsg]);
    setInput("");
    if (textareaRef.current) {
      textareaRef.current.style.height = "auto";
    }
    setLoading(true);

    const conversationHistory: ChatMessage[] = messages.map((m) => ({
      role: m.role,
      content: m.content,
    }));

    try {
      const response: CopilotChatResponse = await copilotApi.chat(workspace, {
        message: trimmed,
        project_id: selectedProjectId || undefined,
        conversation_history: conversationHistory,
        include_graph_context: true,
      });

      const assistantMsg: DisplayMessage = {
        id: `assistant-${Date.now()}`,
        role: "assistant",
        content: response.answer,
        verdictBadge: response.verdict_badge ?? null,
        verdictTone: response.verdict_tone ?? "info",
        verdictTitle: response.verdict_title ?? null,
        verbalAnswer: response.verbal_answer ?? null,
        keyFacts: response.key_facts ?? [],
        proofs: response.proofs ?? [],
        pendingAction: response.pending_action ?? null,
        actionStatus: response.pending_action ? "pending" : undefined,
        actionResult: null,
        projectLabel: response.project_name || selectedProject?.name || "All Projects",
        evidence: response.evidence,
        suggestedFollowups: response.suggested_followups,
        graphAvailable: response.graph_available,
        graphNodesCount: response.graph_nodes_count,
        graphRelationshipsCount: response.graph_relationships_count,
        timestamp: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
      };

      setMessages((prev) => [...prev, assistantMsg]);
    } catch (err: unknown) {
      setError(
        err instanceof Error
          ? err.message
          : "Failed to get response from AI Copilot. Please try again."
      );
    } finally {
      setLoading(false);
    }
  };

  const handleExecutePendingAction = async (
    msgId: string,
    payload: CopilotExecuteActionRequest
  ) => {
    const res = await copilotApi.executeAction(workspace, payload);
    setMessages((prev) =>
      prev.map((m) =>
        m.id === msgId
          ? {
              ...m,
              actionStatus: "executed",
              actionResult: res,
            }
          : m
      )
    );
    void queryClient.invalidateQueries({ queryKey: ["copilot-context", workspace] });
    void queryClient.invalidateQueries({ queryKey: ["projects", workspace] });
    void queryClient.invalidateQueries({ queryKey: ["overview", workspace] });
    void queryClient.invalidateQueries({ queryKey: ["graph-overview", workspace, payload.project_id] });
  };

  const handleDismissPendingAction = (msgId: string) => {
    setMessages((prev) =>
      prev.map((m) => (m.id === msgId ? { ...m, actionStatus: "dismissed" } : m))
    );
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendMessage(input);
    }
  };

  const handleTextareaChange = (e: React.ChangeEvent<HTMLTextAreaElement>) => {
    setInput(e.target.value);
    e.target.style.height = "auto";
    e.target.style.height = `${Math.min(e.target.scrollHeight, 128)}px`;
  };

  const handleCopy = (id: string, text: string) => {
    navigator.clipboard.writeText(text);
    setCopiedId(id);
    setTimeout(() => setCopiedId(null), 2000);
  };

  const handleResetChat = () => {
    setMessages([]);
    setInspectedProof(null);
    setError(null);
    try {
      const storageKey = `agentgraph_copilot_chat_${workspace}_${selectedProjectId || "all"}`;
      sessionStorage.removeItem(storageKey);
    } catch {
      // Ignore
    }
  };

  const togglePinFinding = (msg: DisplayMessage, msgIdx: number) => {
    const existing = pinnedFindings.find((p) => p.messageId === msg.id);
    if (existing) {
      persistPins(pinnedFindings.filter((p) => p.messageId !== msg.id));
      return;
    }
    const prevUserMsg = [...messages.slice(0, msgIdx)]
      .reverse()
      .find((m) => m.role === "user");
    const newPin: PinnedFinding = {
      id: `pin-${Date.now()}`,
      messageId: msg.id,
      projectId: selectedProjectId,
      projectLabel: msg.projectLabel || selectedProject?.name || "All Projects",
      question: prevUserMsg?.content || "Pinned brief",
      verdictBadge: msg.verdictBadge,
      verdictTone: msg.verdictTone,
      verdictTitle:
        msg.verdictTitle || (msg.verbalAnswer || msg.content).slice(0, 96),
      verbalAnswer: msg.verbalAnswer || msg.content,
      keyFacts: msg.keyFacts || [],
      proofs: msg.proofs || [],
      pinnedAt: msg.timestamp,
    };
    persistPins([newPin, ...pinnedFindings]);
  };

  const exportConversationBrief = () => {
    const title = selectedProject ? selectedProject.name : "Workspace Brief";
    const lines: string[] = [
      `# AgentGraph Copilot Brief — ${title}`,
      `Exported: ${new Date().toLocaleString()}`,
      "",
      "---",
      "",
    ];
    for (const msg of messages) {
      if (msg.role === "user") {
        lines.push(`## Question (${msg.timestamp})`, "", msg.content, "");
      } else {
        const header = msg.verdictTitle
          ? `### Answer: ${msg.verdictTitle}`
          : `### Answer (${msg.timestamp})`;
        lines.push(header, "");
        if (msg.keyFacts && msg.keyFacts.length > 0) {
          lines.push(
            msg.keyFacts.map((kf) => `- **${kf.label}:** ${kf.value}`).join("\n"),
            ""
          );
        }
        lines.push(msg.verbalAnswer || msg.content, "");
        if (msg.proofs && msg.proofs.length > 0) {
          lines.push("#### Cited Proofs", "");
          for (const pr of msg.proofs) {
            const link = pr.url ? ` ([GitHub](${pr.url}))` : "";
            lines.push(`- **[${pr.type.toUpperCase()}] ${pr.title}**${link}`);
            if (pr.subtitle) lines.push(`  - ${pr.subtitle}`);
            if (pr.files && pr.files.length > 0) {
              lines.push(
                `  - Files: ${pr.files.slice(0, 10).map((f) => `\`${f}\``).join(", ")}`
              );
            }
          }
          lines.push("");
        }
        lines.push("---", "");
      }
    }
    const slug = (selectedProject?.name || "workspace")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-");
    downloadMarkdownFile(`agentgraph-${slug}-brief.md`, lines.join("\n"));
  };

  const promptActions = useMemo(
    () => [
      {
        title: "Explain This Project",
        hint: "Plain-English brief for newcomers",
        prompt: selectedProject
          ? `What is ${selectedProject.name} about? Explain simply for someone outside the team.`
          : "Compare all projects in this workspace in simple language.",
        accent: "var(--theme-cobalt)",
        soft: "var(--theme-cobalt-soft)",
        icon: Compass,
      },
      {
        title: "Coupling & Blast Radius",
        hint: "Files that change together & impact",
        prompt: "Which files always change together (coupling) and what is the blast radius of top hotspots?",
        accent: "var(--theme-plum)",
        soft: "var(--theme-plum-soft)",
        icon: Network,
      },
      {
        title: "Module Risks & Bus Factor",
        hint: "Single-owner & high-churn folders",
        prompt: "Which directories have the highest risk, single owners, or missing tests?",
        accent: "var(--theme-crimson)",
        soft: "var(--theme-crimson-soft)",
        icon: ShieldAlert,
      },
      {
        title: "Project Health",
        hint: "Workflow safety & red flags",
        prompt: selectedProject
          ? `How's the project health for ${selectedProject.name} and are there any risks?`
          : "How is repository health across the workspace?",
        accent: "var(--theme-amber)",
        soft: "var(--theme-amber-soft)",
        icon: ShieldCheck,
      },
      {
        title: "Track Live Changes",
        hint: "Compare GitHub HEAD & inspect file diffs",
        prompt: "Track live GitHub changes and show the latest commit diff",
        accent: "var(--theme-teal)",
        soft: "var(--theme-teal-soft)",
        icon: History,
      },
      {
        title: "Draft & Push Commit",
        hint: "Generate project notes & review diff before pushing",
        prompt: "Create docs/COPILOT_NOTES.md with a summary and push a commit",
        accent: "var(--theme-forest)",
        soft: "var(--theme-forest-soft)",
        icon: GitCommit,
      },
      {
        title: "Roast This Repo",
        hint: "Honest humor backed by your actual Git history",
        prompt: selectedProject
          ? `Roast ${selectedProject.name}'s commit history`
          : "Roast our workspace repos with real facts",
        accent: "var(--theme-amber)",
        soft: "var(--theme-amber-soft)",
        icon: Smile,
      },
      {
        title: "What To Work On Next",
        hint: "Highest-priority fixes & why",
        prompt: "What should we work on next and why?",
        accent: "var(--theme-forest)",
        soft: "var(--theme-forest-soft)",
        icon: Lightbulb,
      },
      {
        title: "If Project Already Exists",
        hint: "Duplicates & re-sync behavior",
        prompt: "What happens if a project already exists in this workspace?",
        accent: "var(--theme-indigo)",
        soft: "var(--theme-indigo-soft)",
        icon: FolderGit2,
      },
    ],
    [selectedProject]
  );

  const displayedStats =
    selectedProject && activeContext
      ? {
          commits: activeContext.total_commits,
          prs: activeContext.total_pull_requests,
          issues: activeContext.total_issues,
          contributorsCount: activeContext.top_contributors.length,
          contributorsList: activeContext.top_contributors,
          syncedAt: activeContext.synced_at,
          repo: activeContext.github_repo,
        }
      : {
          commits: workspaceTotals.commits,
          prs: workspaceTotals.prs,
          issues: workspaceTotals.issues,
          contributorsCount: workspaceTotals.contributors.length,
          contributorsList: workspaceTotals.contributors.slice(0, 6),
          syncedAt: null,
          repo: null,
        };

  const selectedProofKey = inspectedProof
    ? `${inspectedProof.type}:${inspectedProof.id}`
    : null;

  return (
    <div className="flex flex-col h-[calc(100vh-5.25rem)] max-w-[1460px] mx-auto w-full gap-2.5">
      {/* Mobile-Only Compact Selector Strip (zero desktop vertical overhead) */}
      <div className="flex lg:hidden items-center justify-between gap-2 shrink-0 rounded-xl border border-border bg-card px-3 py-2">
        <div className="flex items-center gap-2 min-w-0">
          <FolderKanban className="h-3.5 w-3.5 text-primary shrink-0" />
          <label htmlFor="copilot-project-select-mobile" className="sr-only">
            Select target project
          </label>
          <select
            id="copilot-project-select-mobile"
            value={selectedProjectId}
            onChange={(e) => {
              const val = e.target.value;
              setSelectedProjectId(val);
              setStoreProjectId(val || null);
            }}
            className="bg-transparent text-xs font-semibold text-foreground focus:outline-none truncate"
          >
            <option value="">All Projects ({projects.length})</option>
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        </div>

        <div className="flex items-center gap-1.5 shrink-0">
          <button
            type="button"
            onClick={() => setPinsDrawerOpen(true)}
            className="inline-flex items-center gap-1 rounded-lg border border-border px-2 py-1 text-[11px] font-medium"
          >
            <Bookmark className="h-3 w-3" />
            <span>{pinnedFindings.length}</span>
          </button>
          {messages.length > 0 && (
            <button
              type="button"
              onClick={handleResetChat}
              className="inline-flex items-center gap-1 rounded-lg border border-border px-2 py-1 text-[11px] font-medium"
            >
              <RotateCcw className="h-3 w-3" />
            </button>
          )}
        </div>
      </div>

      {/* Strictly Vertical-Aligned Side-by-Side Workspace (Zero top bars eating chat space) */}
      <div
        className={cn(
          "grid grid-cols-1 gap-3.5 flex-1 min-h-0 h-full items-stretch",
          inspectedProof
            ? "lg:grid-cols-[248px_minmax(0,1fr)] xl:grid-cols-[248px_minmax(0,1fr)_348px]"
            : "lg:grid-cols-[248px_minmax(0,1fr)]"
        )}
      >
        {/* Left Fixed Vertical Rail — Active Project Banner is always pinned at top, never scrolls away */}
        <aside className="hidden lg:flex flex-col h-full min-h-0 rounded-2xl border border-border/80 bg-card p-3 shadow-xs gap-2.5 overflow-hidden">
          {/* Pinned Active Project Banner Card */}
          <div
            className="rounded-xl border border-border/80 p-2.5 shrink-0"
            style={{
              borderLeftWidth: "3px",
              borderLeftColor: "var(--theme-cobalt)",
              background:
                "linear-gradient(135deg, var(--theme-cobalt-soft) 0%, var(--card) 100%)",
            }}
          >
            <div className="flex items-center justify-between gap-1.5 mb-1">
              <span className="text-[10px] font-semibold uppercase tracking-[0.07em] text-muted-foreground">
                Active Chat Project
              </span>
              {displayedStats.syncedAt && (
                <span className="inline-flex items-center gap-1 text-[10px] font-medium text-[var(--theme-forest)]">
                  <span className="h-1.5 w-1.5 rounded-full bg-[var(--theme-forest)]" />
                  {formatRelativeTime(displayedStats.syncedAt)}
                </span>
              )}
            </div>

            <div className="flex items-center gap-1.5">
              <FolderKanban className="h-3.5 w-3.5 text-primary shrink-0" />
              <label htmlFor="copilot-project-select" className="sr-only">
                Select target project
              </label>
              <select
                id="copilot-project-select"
                value={selectedProjectId}
                onChange={(e) => {
                  const val = e.target.value;
                  setSelectedProjectId(val);
                  setStoreProjectId(val || null);
                }}
                className="w-full bg-transparent text-[13px] font-semibold text-foreground focus:outline-none cursor-pointer truncate"
              >
                <option value="">All Projects ({projects.length})</option>
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </div>

            {displayedStats.repo && (
              <p className="mt-1 font-mono text-[10.5px] text-muted-foreground truncate">
                {displayedStats.repo}
              </p>
            )}

            {/* Compact 2x2 single-glance stats — never clipped */}
            <div className="mt-2 grid grid-cols-2 gap-1.5 text-[11px]">
              <div className="rounded-lg bg-card/90 border border-border/60 px-2 py-1 flex items-center justify-between">
                <span className="text-muted-foreground">Commits</span>
                <strong className="font-semibold tabular-nums text-foreground">
                  {displayedStats.commits}
                </strong>
              </div>
              <div className="rounded-lg bg-card/90 border border-border/60 px-2 py-1 flex items-center justify-between">
                <span className="text-muted-foreground">PRs</span>
                <strong className="font-semibold tabular-nums text-foreground">
                  {displayedStats.prs}
                </strong>
              </div>
              <div className="rounded-lg bg-card/90 border border-border/60 px-2 py-1 flex items-center justify-between">
                <span className="text-muted-foreground">Issues</span>
                <strong className="font-semibold tabular-nums text-foreground">
                  {displayedStats.issues}
                </strong>
              </div>
              <div className="rounded-lg bg-card/90 border border-border/60 px-2 py-1 flex items-center justify-between">
                <span className="text-muted-foreground">People</span>
                <strong className="font-semibold tabular-nums text-foreground">
                  {displayedStats.contributorsCount}
                </strong>
              </div>
            </div>
          </div>

          <div className="flex-1 min-h-0 overflow-y-auto space-y-2.5 pr-0.5">

            {/* Compact Colored Prompt Pills */}
            <div>
              <span className="text-[10px] font-semibold uppercase tracking-[0.07em] text-muted-foreground block mb-1.5 px-0.5">
                Quick Prompts
              </span>
              <div className="space-y-1">
                {promptActions.map((qa) => {
                  const Icon = qa.icon;
                  return (
                    <button
                      key={qa.title}
                      type="button"
                      disabled={loading}
                      onClick={() => sendMessage(qa.prompt)}
                      className="w-full flex items-center gap-2 rounded-xl border border-transparent hover:border-border/80 hover:bg-secondary/60 px-2 py-1.5 text-left transition-colors group"
                    >
                      <span
                        className="rounded-lg p-1.5 shrink-0"
                        style={{ backgroundColor: qa.soft, color: qa.accent }}
                      >
                        <Icon className="h-3.5 w-3.5" />
                      </span>
                      <span className="text-[12px] font-medium text-foreground truncate flex-1">
                        {qa.title}
                      </span>
                      <ChevronRight className="h-3 w-3 text-muted-foreground opacity-0 group-hover:opacity-100 transition-opacity shrink-0" />
                    </button>
                  );
                })}
              </div>
            </div>

            {/* Compact Top Contributors Chips */}
            {displayedStats.contributorsList.length > 0 && (
              <div>
                <span className="text-[10px] font-semibold uppercase tracking-[0.07em] text-muted-foreground block mb-1.5 px-0.5">
                  Team Members
                </span>
                <div className="flex flex-wrap gap-1">
                  {displayedStats.contributorsList.slice(0, 4).map((person, idx) => {
                    const tone = AVATAR_ACCENTS[idx % AVATAR_ACCENTS.length];
                    return (
                      <button
                        key={person}
                        type="button"
                        disabled={loading}
                        onClick={() =>
                          sendMessage(
                            `What did ${person} work on, and which files or pull requests did they handle?`
                          )
                        }
                        className="inline-flex items-center gap-1 rounded-full border border-border/80 bg-background hover:border-primary/40 pl-1 pr-2 py-0.5 text-[11px] font-medium text-foreground max-w-[108px] transition-colors"
                        title={`Ask about ${person}`}
                      >
                        <span
                          className="inline-flex items-center justify-center w-4 h-4 rounded-full text-[9px] font-bold uppercase shrink-0"
                          style={{ backgroundColor: tone.bg, color: tone.fg }}
                        >
                          {person.slice(0, 1)}
                        </span>
                        <span className="truncate">{person}</span>
                      </button>
                    );
                  })}
                </div>
              </div>
            )}
          </div>

          {/* Docked Bottom Actions — Zero top chrome */}
          <div className="pt-2.5 border-t border-border/70 space-y-1.5 shrink-0">
            <div className="grid grid-cols-2 gap-1.5">
              <button
                type="button"
                onClick={() => setPinsDrawerOpen(true)}
                className={cn(
                  "h-8 px-2 rounded-xl border text-[11.5px] font-medium inline-flex items-center justify-center gap-1 transition-colors",
                  pinnedFindings.length > 0
                    ? "border-primary/35 bg-primary/10 text-primary"
                    : "border-border/80 bg-background text-foreground hover:bg-secondary"
                )}
              >
                <Bookmark className="h-3 w-3" />
                <span>Saved ({pinnedFindings.length})</span>
              </button>

              {selectedProject ? (
                <Link
                  href={`/${workspace}/graph?project=${selectedProject.id}`}
                  className="h-8 px-2 rounded-xl border border-border/80 bg-background hover:bg-secondary text-[11.5px] font-medium text-foreground inline-flex items-center justify-center gap-1 transition-colors"
                >
                  <Network className="h-3 w-3 text-primary" />
                  <span>Insights</span>
                  <ExternalLink className="h-2.5 w-2.5 text-muted-foreground" />
                </Link>
              ) : (
                <div />
              )}
            </div>

            {messages.length > 0 && (
              <div className="grid grid-cols-2 gap-1.5">
                <button
                  type="button"
                  onClick={exportConversationBrief}
                  className="h-8 px-2 rounded-xl border border-border/80 bg-background hover:bg-secondary text-[11.5px] font-medium text-foreground inline-flex items-center justify-center gap-1 transition-colors"
                >
                  <Download className="h-3 w-3" />
                  <span>Export</span>
                </button>
                <button
                  type="button"
                  onClick={handleResetChat}
                  className="h-8 px-2 rounded-xl border border-border/80 bg-background hover:bg-secondary text-[11.5px] font-medium text-foreground inline-flex items-center justify-center gap-1 transition-colors"
                >
                  <RotateCcw className="h-3 w-3" />
                  <span>New Chat</span>
                </button>
              </div>
            )}
          </div>
        </aside>

        {/* Full-Height Conversation Canvas (100% of available vertical space) */}
        <section className="flex flex-col h-full min-h-0 rounded-2xl border border-border/80 bg-card shadow-xs overflow-hidden">
          <div className="flex-1 overflow-y-auto px-4 py-5 sm:px-7">
            <div className="max-w-3xl mx-auto">
              {messages.length === 0 ? (
                <div className="py-6 space-y-5">
                  <div className="text-center max-w-xl mx-auto">
                    <div
                      className="inline-flex items-center gap-1.5 rounded-full border border-border/80 px-3 py-1 text-[11px] font-semibold mb-3"
                      style={{
                        backgroundColor: "var(--theme-cobalt-soft)",
                        color: "var(--theme-cobalt)",
                      }}
                    >
                      <Sparkles className="h-3 w-3" />
                      <span>
                        {selectedProject ? selectedProject.name : "All Workspace Projects"}
                      </span>
                    </div>
                    <h2 className="text-xl font-semibold tracking-tight text-foreground">
                      {selectedProject
                        ? `Ask anything about ${selectedProject.name}`
                        : "Ask anything across your projects"}
                    </h2>
                    <p className="mt-1.5 text-[13px] text-muted-foreground leading-relaxed">
                      Plain-English answers for technical or non-technical questions — paired with clickable proof cards you can verify on GitHub.
                    </p>
                  </div>

                  {/* Clean 2x2 Color-Accented Starter Cards (fits smoothly in one viewport) */}
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                    {promptActions.slice(0, 4).map((card) => {
                      const Icon = card.icon;
                      return (
                        <button
                          key={card.title}
                          type="button"
                          onClick={() => sendMessage(card.prompt)}
                          className="group rounded-xl border border-border/80 bg-background/80 hover:bg-card hover:border-foreground/25 hover:shadow-xs p-3.5 text-left transition-all flex items-start gap-3"
                          style={{
                            borderLeftWidth: "3px",
                            borderLeftColor: card.accent,
                          }}
                        >
                          <span
                            className="inline-flex items-center justify-center w-8 h-8 rounded-lg shrink-0 mt-0.5"
                            style={{ backgroundColor: card.soft, color: card.accent }}
                          >
                            <Icon className="h-4 w-4" />
                          </span>
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center justify-between gap-1">
                              <h3 className="text-[13px] font-semibold text-foreground group-hover:text-primary transition-colors">
                                {card.title}
                              </h3>
                              <ChevronRight className="h-3.5 w-3.5 text-muted-foreground group-hover:translate-x-0.5 transition-transform shrink-0" />
                            </div>
                            <p className="mt-0.5 text-[11.5px] text-muted-foreground leading-relaxed">
                              {card.hint}
                            </p>
                          </div>
                        </button>
                      );
                    })}
                  </div>
                </div>
              ) : (
                <div className="space-y-5 pb-2">
                  <AnimatePresence initial={false}>
                    {messages.map((msg, msgIdx) => {
                      if (msg.role === "user") {
                        return (
                          <motion.div
                            key={msg.id}
                            initial={shouldReduceMotion ? false : { opacity: 0, y: 6 }}
                            animate={{ opacity: 1, y: 0 }}
                            transition={{ duration: shouldReduceMotion ? 0 : 0.16 }}
                            className="flex justify-end"
                          >
                            <div className="max-w-[82%] rounded-2xl rounded-tr-sm bg-primary text-primary-foreground px-4 py-2.5 shadow-xs">
                              <p className="whitespace-pre-wrap leading-relaxed text-[13.5px]">
                                {msg.content}
                              </p>
                            </div>
                          </motion.div>
                        );
                      }

                      const verdictStyle = getVerdictStyle(msg.verdictTone);
                      const VerdictIcon = verdictStyle.Icon;
                      const isPinned = pinnedFindings.some((p) => p.messageId === msg.id);
                      const cleanBody = msg.verbalAnswer || msg.content;
                      const hasProofCards = Boolean(msg.proofs && msg.proofs.length > 0);

                      return (
                        <motion.div
                          key={msg.id}
                          initial={shouldReduceMotion ? false : { opacity: 0, y: 8 }}
                          animate={{ opacity: 1, y: 0 }}
                          transition={{ duration: shouldReduceMotion ? 0 : 0.18 }}
                          className="flex gap-2.5 justify-start"
                        >
                          <div className="h-7 w-7 rounded-xl border border-primary/20 bg-primary/10 text-primary flex items-center justify-center shrink-0 mt-1 hidden sm:flex">
                            <MessageSquareCode className="h-3.5 w-3.5" />
                          </div>

                          <div className="w-full rounded-2xl border border-border/85 bg-background/80 dark:bg-secondary/25 shadow-xs overflow-hidden">
                            {/* Verdict Banner */}
                            <div
                              className="px-4 py-2.5 border-b border-border/65 bg-card"
                              style={{
                                borderLeftWidth: "3px",
                                borderLeftColor: verdictStyle.accent,
                              }}
                            >
                              <div className="flex flex-wrap items-center justify-between gap-2">
                                <div className="flex flex-wrap items-center gap-1.5">
                                  <span
                                    className="inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[11px] font-semibold"
                                    style={{
                                      backgroundColor: verdictStyle.bg,
                                      color: verdictStyle.fg,
                                    }}
                                  >
                                    <VerdictIcon className="h-3 w-3" />
                                    <span>{msg.verdictBadge || "Copilot Brief"}</span>
                                  </span>

                                  {msg.projectLabel && (
                                    <span className="rounded-full border border-border/80 bg-secondary/70 px-2 py-0.5 text-[10.5px] font-medium text-muted-foreground">
                                      {msg.projectLabel}
                                    </span>
                                  )}
                                </div>

                                <div className="flex items-center gap-1 text-[11px] text-muted-foreground">
                                  <span className="mr-1">{msg.timestamp}</span>
                                  <button
                                    type="button"
                                    onClick={() => togglePinFinding(msg, msgIdx)}
                                    className={cn(
                                      "inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[11px] font-medium transition-colors",
                                      isPinned
                                        ? "bg-primary/12 text-primary"
                                        : "hover:bg-accent hover:text-foreground"
                                    )}
                                  >
                                    {isPinned ? (
                                      <>
                                        <BookmarkCheck className="h-3 w-3" />
                                        <span>Saved</span>
                                      </>
                                    ) : (
                                      <>
                                        <Bookmark className="h-3 w-3" />
                                        <span>Save</span>
                                      </>
                                    )}
                                  </button>

                                  <button
                                    type="button"
                                    onClick={() => handleCopy(msg.id, msg.content)}
                                    className="inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[11px] font-medium hover:bg-accent hover:text-foreground transition-colors"
                                  >
                                    {copiedId === msg.id ? (
                                      <>
                                        <Check className="h-3 w-3 text-[var(--theme-forest)]" />
                                        <span>Copied</span>
                                      </>
                                    ) : (
                                      <>
                                        <Copy className="h-3 w-3" />
                                        <span>Copy</span>
                                      </>
                                    )}
                                  </button>
                                </div>
                              </div>

                              {msg.verdictTitle && (
                                <h3 className="mt-1.5 text-[14.5px] font-semibold text-foreground leading-snug tracking-tight">
                                  {msg.verdictTitle}
                                </h3>
                              )}
                            </div>

                            {/* Verbal Brief + Key Facts + Compact Proofs */}
                            <div className="px-4 py-3.5 space-y-3">
                              <div className="text-[14px] leading-[1.68] text-foreground">
                                <MarkdownContent
                                  content={cleanBody}
                                  workspaceSlug={workspace}
                                  projectId={selectedProjectId}
                                />
                              </div>

                              {msg.keyFacts && msg.keyFacts.length > 0 && (
                                <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                                  {msg.keyFacts.map((fact, fIdx) => {
                                    const toneStyle = getFactToneStyle(fact.tone);
                                    return (
                                      <div
                                        key={`${fact.label}-${fIdx}`}
                                        className="rounded-xl border border-border/75 bg-card px-2.5 py-1.5"
                                        style={
                                          toneStyle
                                            ? {
                                                backgroundColor: toneStyle.bg,
                                                borderColor: "transparent",
                                              }
                                            : undefined
                                        }
                                      >
                                        <span className="block text-[10px] font-semibold uppercase tracking-[0.06em] text-muted-foreground">
                                          {fact.label}
                                        </span>
                                        <span
                                          className="mt-0.5 block text-[12.5px] font-semibold truncate"
                                          style={toneStyle ? { color: toneStyle.fg } : undefined}
                                          title={fact.value}
                                        >
                                          {fact.value}
                                        </span>
                                      </div>
                                    );
                                  })}
                                </div>
                              )}

                              {msg.pendingAction && (
                                <PendingActionCard
                                  action={msg.pendingAction}
                                  status={msg.actionStatus ?? "pending"}
                                  result={msg.actionResult}
                                  onExecute={(payload) =>
                                    handleExecutePendingAction(msg.id, payload)
                                  }
                                  onDismiss={() => handleDismissPendingAction(msg.id)}
                                />
                              )}

                              {hasProofCards ? (
                                <ProofCardsGrid
                                  proofs={msg.proofs!}
                                  selectedProofKey={selectedProofKey}
                                  onInspect={(proof) =>
                                    setInspectedProof((curr) =>
                                      curr && curr.type === proof.type && curr.id === proof.id
                                        ? null
                                        : proof
                                    )
                                  }
                                />
                              ) : (
                                msg.evidence &&
                                msg.evidence.length > 0 && (
                                  <EvidenceBar
                                    evidence={msg.evidence}
                                    workspaceSlug={workspace}
                                    projectId={selectedProjectId}
                                  />
                                )
                              )}

                              {msg.suggestedFollowups && msg.suggestedFollowups.length > 0 && (
                                <div className="pt-2.5 border-t border-border/60 flex flex-wrap items-center gap-1.5">
                                  <span className="text-[10.5px] font-semibold uppercase tracking-wider text-muted-foreground mr-1">
                                    Follow up:
                                  </span>
                                  {msg.suggestedFollowups.map((followup, idx) => (
                                    <button
                                      key={idx}
                                      type="button"
                                      onClick={() => sendMessage(followup)}
                                      disabled={loading}
                                      className="text-left text-[11.5px] rounded-xl border border-border/80 bg-card hover:bg-accent hover:border-primary/40 px-2.5 py-1 text-foreground/90 transition-colors inline-flex items-center gap-1"
                                    >
                                      <span>{followup}</span>
                                      <ChevronRight className="h-3 w-3 text-muted-foreground shrink-0" />
                                    </button>
                                  ))}
                                </div>
                              )}
                            </div>
                          </div>
                        </motion.div>
                      );
                    })}

                    {loading && (
                      <motion.div
                        initial={shouldReduceMotion ? false : { opacity: 0 }}
                        animate={{ opacity: 1 }}
                        className="flex gap-2.5 justify-start"
                      >
                        <div className="h-7 w-7 rounded-xl border border-primary/20 bg-primary/10 text-primary flex items-center justify-center shrink-0">
                          <Sparkles className="h-3.5 w-3.5" />
                        </div>
                        <div className="rounded-2xl rounded-tl-sm border border-border/75 bg-background/70 dark:bg-secondary/35 px-4 py-2.5 flex items-center gap-2 text-xs text-muted-foreground">
                          <div className="flex gap-1 items-center">
                            {[0, 1, 2].map((i) => (
                              <span
                                key={i}
                                className={cn(
                                  "h-1.5 w-1.5 rounded-full bg-primary/70",
                                  !shouldReduceMotion && "animate-bounce"
                                )}
                                style={
                                  shouldReduceMotion
                                    ? undefined
                                    : { animationDelay: `${i * 0.15}s` }
                                }
                              />
                            ))}
                          </div>
                          <span>Reading project history, issues, PRs, and health checks…</span>
                        </div>
                      </motion.div>
                    )}
                  </AnimatePresence>
                </div>
              )}
              <div ref={bottomRef} />
            </div>
          </div>

          {error && (
            <div className="px-4 sm:px-7 pb-2 max-w-3xl mx-auto w-full">
              <Alert variant="error" className="text-xs py-2">
                <span>{error}</span>
              </Alert>
            </div>
          )}

          {/* Lean Bottom Input Dock (No extra stacked chrome stealing chat height) */}
          <div className="border-t border-border/75 bg-background/75 dark:bg-card px-4 py-2.5 sm:px-7 shrink-0">
            <div className="max-w-3xl mx-auto flex items-end gap-2 rounded-2xl border border-border/90 bg-card p-1.5 shadow-xs focus-within:ring-2 focus-within:ring-ring focus-within:border-primary transition-all">
              <textarea
                ref={textareaRef}
                value={input}
                onChange={handleTextareaChange}
                onKeyDown={handleKeyDown}
                rows={1}
                placeholder={
                  selectedProject
                    ? `Ask anything about ${selectedProject.name}…`
                    : "Ask anything across your projects…"
                }
                className="flex-1 max-h-32 min-h-[36px] resize-none bg-transparent px-3 py-1.5 text-sm text-foreground focus:outline-none placeholder:text-muted-foreground/70 leading-relaxed"
              />
              <Button
                type="button"
                onClick={() => sendMessage(input)}
                disabled={!input.trim() || loading}
                size="icon"
                aria-label="Send message"
                className="h-9 w-9 rounded-xl shrink-0 transition-transform active:scale-95"
              >
                <Send className="h-4 w-4" />
              </Button>
            </div>
          </div>
        </section>

        {/* Desktop Inline Proof Inspector Drawer */}
        {inspectedProof && (
          <div className="hidden xl:block min-h-0 h-full">
            <ProofInspectorDrawer
              proof={inspectedProof}
              projectName={selectedProject?.name || "All Projects"}
              workspaceSlug={workspace}
              projectId={selectedProjectId || undefined}
              onClose={() => setInspectedProof(null)}
              onAskPrompt={(prompt) => sendMessage(prompt)}
            />
          </div>
        )}
      </div>

      {/* Tablet / Mobile Slide-Over Proof Inspector */}
      {inspectedProof && (
        <div
          className="xl:hidden fixed inset-0 z-50 flex justify-end bg-black/40 backdrop-blur-[1px]"
          onClick={() => setInspectedProof(null)}
        >
          <div
            className="w-full max-w-[390px] h-full p-3 bg-transparent"
            onClick={(e) => e.stopPropagation()}
          >
            <ProofInspectorDrawer
              proof={inspectedProof}
              projectName={selectedProject?.name || "All Projects"}
              workspaceSlug={workspace}
              projectId={selectedProjectId || undefined}
              onClose={() => setInspectedProof(null)}
              onAskPrompt={(prompt) => {
                setInspectedProof(null);
                sendMessage(prompt);
              }}
            />
          </div>
        </div>
      )}

      {/* Slide-Over Saved Briefs Drawer */}
      {pinsDrawerOpen && (
        <div
          className="fixed inset-0 z-50 flex justify-end bg-black/35 backdrop-blur-[1px]"
          onClick={() => setPinsDrawerOpen(false)}
        >
          <aside
            aria-label="Saved Briefs"
            className="w-full max-w-[380px] h-full bg-card border-l border-border shadow-xl flex flex-col"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="px-4 py-3.5 border-b border-border flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <BookmarkCheck className="h-4 w-4 text-primary" />
                <h3 className="text-sm font-semibold text-foreground">
                  Saved Briefs ({pinnedFindings.length})
                </h3>
              </div>
              <button
                type="button"
                onClick={() => setPinsDrawerOpen(false)}
                aria-label="Close saved briefs"
                className="p-1.5 rounded-lg text-muted-foreground hover:text-foreground hover:bg-secondary"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="flex-1 overflow-y-auto p-4 space-y-3">
              {pinnedFindings.length === 0 ? (
                <div className="py-12 px-4 text-center">
                  <Bookmark className="h-7 w-7 text-muted-foreground/60 mx-auto mb-2.5" />
                  <p className="text-sm font-medium text-foreground">No saved briefs yet</p>
                  <p className="text-xs text-muted-foreground mt-1 leading-relaxed">
                    Click <strong>Save</strong> on any Copilot answer to bookmark key summaries and proofs here.
                  </p>
                </div>
              ) : (
                pinnedFindings.map((pin) => {
                  const vStyle = getVerdictStyle(pin.verdictTone);
                  return (
                    <div
                      key={pin.id}
                      className="rounded-xl border border-border/85 bg-background/80 p-3.5 space-y-2"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span
                          className="inline-flex items-center px-2 py-0.5 rounded-full text-[10.5px] font-semibold"
                          style={{ backgroundColor: vStyle.bg, color: vStyle.fg }}
                        >
                          {pin.verdictBadge || "Saved"}
                        </span>
                        <button
                          type="button"
                          onClick={() =>
                            persistPins(pinnedFindings.filter((p) => p.id !== pin.id))
                          }
                          aria-label="Remove saved brief"
                          className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-secondary"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>

                      <p className="text-[13px] font-semibold text-foreground leading-snug">
                        {pin.verdictTitle}
                      </p>
                      <p className="text-[11.5px] text-muted-foreground line-clamp-2">
                        {pin.projectLabel} · {pin.question}
                      </p>

                      <div className="flex items-center justify-between gap-2 pt-1.5 border-t border-border/60">
                        <button
                          type="button"
                          onClick={() => {
                            setPinsDrawerOpen(false);
                            sendMessage(pin.question);
                          }}
                          className="text-xs font-medium text-primary hover:underline"
                        >
                          Ask again
                        </button>
                        {pin.proofs.length > 0 && (
                          <button
                            type="button"
                            onClick={() => {
                              setPinsDrawerOpen(false);
                              setInspectedProof(pin.proofs[0]);
                            }}
                            className="text-xs font-medium text-muted-foreground hover:text-foreground"
                          >
                            Inspect proof ({pin.proofs.length})
                          </button>
                        )}
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </aside>
        </div>
      )}
    </div>
  );
}
