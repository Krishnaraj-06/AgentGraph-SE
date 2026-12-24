"use client";

import { use, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { motion, AnimatePresence } from "framer-motion";
import {
  Send,
  MessageSquareCode,
  Sparkles,
  GitBranch,
  FolderKanban,
  RotateCcw,
  GitCommit,
  CheckCircle2,
  Users,
  Network,
  Share2,
  ExternalLink,
  ChevronRight,
  AlertCircle,
  Copy,
  Check,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent } from "@/components/ui/card";
import { Alert } from "@/components/ui/alert";
import { cn } from "@/lib/utils";
import { projectsApi } from "@/lib/projects-api";
import { useAuthStore } from "@/lib/store";
import {
  copilotApi,
  type ChatMessage,
  type CopilotChatResponse,
  type CopilotEvidence,
  type CopilotProjectContext,
} from "@/lib/copilot-api";
import type { Project } from "@/types";
import { MarkdownContent } from "@/components/copilot/markdown-content";
import { EvidenceBar } from "@/components/copilot/evidence-pill";

interface Props {
  params: Promise<{ workspace: string }>;
}

interface DisplayMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  evidence?: CopilotEvidence[];
  suggestedFollowups?: string[];
  graphAvailable?: boolean;
  graphNodesCount?: number;
  graphRelationshipsCount?: number;
  timestamp: string;
}

export default function CopilotPage({ params }: Props) {
  const { workspace } = use(params);
  const searchParams = useSearchParams();
  const initialProjectId = searchParams.get("project");

  const [selectedProjectId, setSelectedProjectId] = useState<string>("");

  const { selectedProjectId: storeProjectId, setSelectedProjectId: setStoreProjectId } =
    useAuthStore();

  const {
    data: projects = [],
    isLoading: projectsLoading,
    error: projectsErr,
  } = useQuery({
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

  const loadingContext = projectsLoading && projects.length === 0;

  const [messages, setMessages] = useState<DisplayMessage[]>([]);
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
    if (projects.length === 0) return;

    let chosenId = "";
    if (initialProjectId && projects.some((p) => p.id === initialProjectId)) {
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

  // Restore conversation from sessionStorage when project changes
  useEffect(() => {
    if (!workspace) return;
    try {
      const storageKey = `agentgraph_copilot_chat_${workspace}_${selectedProjectId || "all"}`;
      const saved = sessionStorage.getItem(storageKey);
      if (saved) {
        setMessages(JSON.parse(saved));
      } else {
        setMessages([]);
      }
    } catch {
      // Ignore storage errors
    }
  }, [workspace, selectedProjectId]);

  // Save conversation to sessionStorage
  useEffect(() => {
    if (!workspace || messages.length === 0) return;
    try {
      const storageKey = `agentgraph_copilot_chat_${workspace}_${selectedProjectId || "all"}`;
      sessionStorage.setItem(storageKey, JSON.stringify(messages));
    } catch {
      // Ignore storage errors
    }
  }, [workspace, selectedProjectId, messages]);

  // Auto-scroll when messages update
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, loading]);

  const selectedProject = useMemo(
    () => projects.find((p) => p.id === selectedProjectId),
    [projects, selectedProjectId]
  );

  const activeContext = useMemo(
    () => (selectedProjectId ? projectContexts[selectedProjectId] : null),
    [projectContexts, selectedProjectId]
  );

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
    setLoading(true);

    // Prepare conversation history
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
        err instanceof Error ? err.message : "Failed to get response from AI Copilot. Please try again."
      );
    } finally {
      setLoading(false);
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendMessage(input);
    }
  };

  const handleCopy = (id: string, text: string) => {
    navigator.clipboard.writeText(text);
    setCopiedId(id);
    setTimeout(() => setCopiedId(null), 2000);
  };

  const handleResetChat = () => {
    setMessages([]);
    setError(null);
    try {
      const storageKey = `agentgraph_copilot_chat_${workspace}_${selectedProjectId || "all"}`;
      sessionStorage.removeItem(storageKey);
    } catch {
      // Ignore
    }
  };

  return (
    <div className="flex flex-col h-[calc(100vh-3.5rem-3rem)] animate-fade-in max-w-6xl mx-auto w-full">
      {/* Top Header / Project Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 mb-4 pb-3 border-b">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-xl font-semibold tracking-tight">AI Engineering Copilot</h2>
            <Badge variant="outline" className="text-[10px] font-mono tracking-wide uppercase bg-primary/5 text-primary border-primary/20">
              Graph + Multi-Agent
            </Badge>
          </div>
          <p className="text-xs text-muted-foreground mt-0.5">
            Ask questions about code history, developers, sprint issues, and the knowledge graph.
          </p>
        </div>

        <div className="flex items-center gap-2.5">
          {/* Project Selector */}
          <div className="flex items-center gap-1.5 bg-card border rounded-lg px-2.5 py-1 text-xs">
            <FolderKanban className="h-3.5 w-3.5 text-muted-foreground" />
            <select
              value={selectedProjectId}
              onChange={(e) => {
                const val = e.target.value;
                setSelectedProjectId(val);
                setStoreProjectId(val || null);
              }}
              className="bg-transparent text-xs font-medium focus:outline-none cursor-pointer pr-1"
            >
              <option value="">All Projects</option>
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </div>

          {/* Graph Status Pill */}
          {selectedProject && (
            <Link
              href={`/${workspace}/graph?project=${selectedProject.id}`}
              className={cn(
                "inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium border transition-colors",
                activeContext?.graph_available
                  ? "bg-[#166534]/10 text-[#166534] dark:text-[#6ee7b7] border-[#166534]/25 hover:bg-[#166534]/18"
                  : "bg-[#b4690e]/10 text-[#b4690e] dark:text-[#fcd34d] border-[#b4690e]/25 hover:bg-[#b4690e]/18"
              )}
            >
              <Network className="h-3.5 w-3.5" />
              <span>
                {activeContext?.graph_available
                  ? `Graph (${activeContext.graph_nodes_count} nodes)`
                  : "Graph pending"}
              </span>
              <ExternalLink className="h-3 w-3 opacity-70" />
            </Link>
          )}

          {/* Reset chat */}
          {messages.length > 0 && (
            <Button
              variant="outline"
              size="sm"
              onClick={handleResetChat}
              className="h-8 gap-1 text-xs"
            >
              <RotateCcw className="h-3 w-3" />
              New Chat
            </Button>
          )}
        </div>
      </div>

      {/* Main Chat Container */}
      <div className="flex-1 overflow-y-auto rounded-xl border bg-card p-4 space-y-4">
        {messages.length === 0 ? (
          /* Welcome View */
          <div className="flex flex-col items-center justify-center min-h-[460px] text-center px-4 py-8">
            <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-primary/10 mb-3 shadow-inner">
              <Sparkles className="h-6 w-6 text-primary" />
            </div>

            <h3 className="text-lg font-semibold tracking-tight mb-1">
              {selectedProject
                ? `Ask anything about ${selectedProject.name}`
                : "Ask anything about your workspace projects"}
            </h3>

            <p className="text-xs text-muted-foreground max-w-md mb-6 leading-relaxed">
              The AI Copilot traverses your Neo4j Knowledge Graph and analyzes GitHub commits,
              pull requests, and Jira sprint issues to provide explainable answers with citations.
            </p>

            {/* Quick telemetry card if a project is selected */}
            {selectedProject && activeContext && (
              <div className="w-full max-w-xl mb-6 grid grid-cols-2 sm:grid-cols-4 gap-2 text-left">
                <div className="p-2.5 rounded-lg border bg-muted/30">
                  <span className="text-[10px] text-muted-foreground uppercase font-semibold block">
                    Commits
                  </span>
                  <span className="text-sm font-bold text-foreground">
                    {activeContext.total_commits}
                  </span>
                </div>
                <div className="p-2.5 rounded-lg border bg-muted/30">
                  <span className="text-[10px] text-muted-foreground uppercase font-semibold block">
                    Pull Requests
                  </span>
                  <span className="text-sm font-bold text-foreground">
                    {activeContext.total_pull_requests}
                  </span>
                </div>
                <div className="p-2.5 rounded-lg border bg-muted/30">
                  <span className="text-[10px] text-muted-foreground uppercase font-semibold block">
                    Issues
                  </span>
                  <span className="text-sm font-bold text-foreground">
                    {activeContext.total_issues}
                  </span>
                </div>
                <div className="p-2.5 rounded-lg border bg-muted/30">
                  <span className="text-[10px] text-muted-foreground uppercase font-semibold block">
                    Graph Nodes
                  </span>
                  <span className="text-sm font-bold text-foreground">
                    {activeContext.graph_nodes_count}
                  </span>
                </div>
              </div>
            )}

            {/* Categorized Prompt Suggestions */}
            <div className="w-full max-w-2xl grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-left">
              <PromptCard
                icon={<Network className="h-4 w-4 text-[#166534] dark:text-[#6ee7b7]" />}
                title="Knowledge Graph & Topology"
                description={
                  selectedProject
                    ? `What is in ${selectedProject.name}'s knowledge graph?`
                    : "What is in the project knowledge graph?"
                }
                onClick={() =>
                  sendMessage(
                    selectedProject
                      ? `What is in ${selectedProject.name}'s knowledge graph?`
                      : "What is in the project knowledge graph?"
                  )
                }
              />
              <PromptCard
                icon={<Share2 className="h-4 w-4 text-primary" />}
                title="Graph References"
                description="Show the link between issues and commits in the knowledge graph."
                onClick={() =>
                  sendMessage("Show the link between issues and commits in the knowledge graph.")
                }
              />
              <PromptCard
                icon={<Users className="h-4 w-4 text-[#4b3fa8] dark:text-[#988ef0]" />}
                title="Team & Collaboration"
                description="Who are the top contributors and how do developers collaborate?"
                onClick={() =>
                  sendMessage("Who are the top contributors and how do developers collaborate?")
                }
              />
              <PromptCard
                icon={<AlertCircle className="h-4 w-4 text-[#b4690e] dark:text-[#fcd34d]" />}
                title="Sprint Risks & Blockers"
                description="What open issues or pull requests are currently at risk or blocking?"
                onClick={() =>
                  sendMessage("What open issues or pull requests are currently at risk or blocking?")
                }
              />
            </div>
          </div>
        ) : (
          /* Message List */
          <AnimatePresence initial={false}>
            {messages.map((msg) => (
              <motion.div
                key={msg.id}
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.2 }}
                className={cn("flex gap-3", msg.role === "user" ? "justify-end" : "justify-start")}
              >
                {msg.role === "assistant" && (
                  <div className="h-8 w-8 rounded-xl bg-primary/10 text-primary flex items-center justify-center shrink-0 mt-0.5 shadow-sm">
                    <Sparkles className="h-4 w-4" />
                  </div>
                )}

                <div
                  className={cn(
                    "max-w-[85%] rounded-2xl px-4 py-3 text-sm shadow-sm",
                    msg.role === "user"
                      ? "bg-primary text-primary-foreground rounded-tr-sm"
                      : "bg-muted/80 text-foreground border border-border/60 rounded-tl-sm"
                  )}
                >
                  {/* Assistant response header bar with copy button */}
                  {msg.role === "assistant" && (
                    <div className="flex items-center justify-between gap-2 mb-2 pb-1.5 border-b border-border/40 text-[11px] text-muted-foreground">
                      <span className="font-semibold text-foreground flex items-center gap-1.5">
                        <MessageSquareCode className="h-3 w-3 text-primary" />
                        AI Copilot
                      </span>
                      <div className="flex items-center gap-2">
                        <span>{msg.timestamp}</span>
                        <button
                          onClick={() => handleCopy(msg.id, msg.content)}
                          className="hover:text-foreground transition-colors p-0.5 rounded"
                          title="Copy answer"
                        >
                          {copiedId === msg.id ? (
                            <Check className="h-3 w-3 text-emerald-500" />
                          ) : (
                            <Copy className="h-3 w-3" />
                          )}
                        </button>
                      </div>
                    </div>
                  )}

                  {/* Message Content */}
                  {msg.role === "assistant" ? (
                    <MarkdownContent
                      content={msg.content}
                      workspaceSlug={workspace}
                      projectId={selectedProjectId}
                    />
                  ) : (
                    <p className="whitespace-pre-wrap leading-relaxed">{msg.content}</p>
                  )}

                  {/* Evidence Citations Drawer */}
                  {msg.role === "assistant" && msg.evidence && msg.evidence.length > 0 && (
                    <EvidenceBar
                      evidence={msg.evidence}
                      workspaceSlug={workspace}
                      projectId={selectedProjectId}
                    />
                  )}

                  {/* Suggested Followups */}
                  {msg.role === "assistant" &&
                    msg.suggestedFollowups &&
                    msg.suggestedFollowups.length > 0 && (
                      <div className="mt-3 pt-2.5 border-t border-border/40">
                        <span className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground block mb-1.5">
                          Suggested follow-ups:
                        </span>
                        <div className="flex flex-wrap gap-1.5">
                          {msg.suggestedFollowups.map((followup, idx) => (
                            <button
                              key={idx}
                              onClick={() => sendMessage(followup)}
                              disabled={loading}
                              className="text-left text-xs bg-card hover:bg-accent border border-border/70 rounded-md px-2.5 py-1 text-muted-foreground hover:text-foreground transition-colors flex items-center gap-1"
                            >
                              <span>{followup}</span>
                              <ChevronRight className="h-3 w-3 opacity-60 shrink-0" />
                            </button>
                          ))}
                        </div>
                      </div>
                    )}
                </div>
              </motion.div>
            ))}

            {/* Loading Indicator */}
            {loading && (
              <motion.div
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                className="flex gap-3 justify-start"
              >
                <div className="h-8 w-8 rounded-xl bg-primary/10 text-primary flex items-center justify-center shrink-0">
                  <Sparkles className="h-4 w-4 animate-spin-slow" />
                </div>
                <div className="bg-muted/80 border border-border/60 rounded-2xl rounded-tl-sm px-4 py-3 flex items-center gap-2.5 text-xs text-muted-foreground">
                  <div className="flex gap-1 items-center">
                    {[0, 1, 2].map((i) => (
                      <span
                        key={i}
                        className="h-1.5 w-1.5 rounded-full bg-primary/60 animate-bounce"
                        style={{ animationDelay: `${i * 0.15}s` }}
                      />
                    ))}
                  </div>
                  <span>Reasoning over Knowledge Graph & telemetry...</span>
                </div>
              </motion.div>
            )}
          </AnimatePresence>
        )}
        <div ref={bottomRef} />
      </div>

      {/* Error alert if any */}
      {error && (
        <Alert variant="error" className="mt-2 text-xs py-2">
          <span>{error}</span>
        </Alert>
      )}

      {/* Input area */}
      <div className="mt-3 flex flex-col gap-1.5">
        <div className="relative flex items-end gap-2 border rounded-xl bg-card p-2 shadow-sm focus-within:ring-2 focus-within:ring-ring focus-within:border-primary transition-all">
          <textarea
            ref={textareaRef}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={handleKeyDown}
            rows={1}
            placeholder={
              selectedProject
                ? `Ask anything about ${selectedProject.name} or its knowledge graph...`
                : "Ask about projects, commits, issues, or graph topology..."
            }
            className="flex-1 max-h-32 min-h-[38px] resize-none bg-transparent px-2 py-1.5 text-sm focus:outline-none placeholder:text-muted-foreground/60 leading-relaxed"
          />

          <Button
            onClick={() => sendMessage(input)}
            disabled={!input.trim() || loading}
            size="icon"
            className="h-9 w-9 rounded-lg shrink-0 transition-transform active:scale-95"
          >
            <Send className="h-4 w-4" />
          </Button>
        </div>

        <div className="flex items-center justify-between text-[11px] text-muted-foreground px-1">
          <span>
            {selectedProject ? (
              <>
                Target: <strong className="text-foreground">{selectedProject.name}</strong>
              </>
            ) : (
              "Target: All Projects in Workspace"
            )}
          </span>
          <span>Press Enter to send, Shift+Enter for new line</span>
        </div>
      </div>
    </div>
  );
}

function PromptCard({
  icon,
  title,
  description,
  onClick,
}: {
  icon: React.ReactNode;
  title: string;
  description: string;
  onClick: () => void;
}) {
  return (
    <button
      onClick={onClick}
      className="group relative rounded-xl border bg-card/60 p-3.5 hover:bg-accent/60 hover:border-primary/40 transition-all text-left flex items-start gap-3 shadow-xs"
    >
      <div className="rounded-lg bg-muted p-2 group-hover:bg-primary/10 transition-colors shrink-0 mt-0.5">
        {icon}
      </div>
      <div className="flex-1 min-w-0">
        <h4 className="text-xs font-semibold text-foreground group-hover:text-primary transition-colors flex items-center justify-between">
          {title}
          <ChevronRight className="h-3 w-3 text-muted-foreground group-hover:translate-x-0.5 transition-transform" />
        </h4>
        <p className="text-xs text-muted-foreground mt-0.5 line-clamp-2 leading-relaxed">
          {description}
        </p>
      </div>
    </button>
  );
}
