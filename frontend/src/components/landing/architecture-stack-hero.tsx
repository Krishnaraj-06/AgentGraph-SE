"use client";

import { useEffect, useId, useState } from "react";
import { motion, useReducedMotion } from "framer-motion";
import {
  CircleDot,
  Database,
  GitBranch,
  GitCommit,
  Github,
  GitPullRequest,
  Layers,
  ListChecks,
  Network,
  Sparkles,
} from "lucide-react";
import type { LiveConnectionState } from "./live-workspace-panel";
import { cn } from "@/lib/utils";

export type TierFocus = "graph" | "agents" | "health";

export function ArchitectureStackHero({
  connection,
  paused = false,
  activeFocus,
  onSelectFocus,
}: {
  connection: LiveConnectionState;
  paused?: boolean;
  activeFocus: TierFocus | null;
  onSelectFocus: (focus: TierFocus) => void;
}) {
  const uid = useId().replace(/:/g, "");
  const prefersReduced = useReducedMotion();
  const [hoveredTier, setHoveredTier] = useState<TierFocus | null>(null);
  const [step, setStep] = useState(0);

  const animateMotion = !prefersReduced && !paused;

  useEffect(() => {
    if (!animateMotion) return;
    const id = setInterval(() => {
      setStep((s) => (s + 1) % 3);
    }, 2200);
    return () => clearInterval(id);
  }, [animateMotion]);

  const services = connection.health?.services ?? {};
  const allOk =
    Object.keys(services).length > 0 &&
    Object.values(services).every((v) => v === "ok");

  return (
    <div className="relative w-full py-2 select-none">
      <div className="relative space-y-3">
        <motion.button
          type="button"
          onMouseEnter={() => setHoveredTier("agents")}
          onMouseLeave={() => setHoveredTier(null)}
          onClick={() => onSelectFocus("agents")}
          animate={
            animateMotion
              ? {
                  y: hoveredTier === "agents" ? -4 : 0,
                  scale: hoveredTier === "agents" ? 1.015 : 1,
                }
              : undefined
          }
          transition={{ type: "spring", stiffness: 320, damping: 24 }}
          className={cn(
            "w-full text-left rounded-2xl border bg-card p-4 shadow-sm transition-colors relative overflow-hidden focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            activeFocus === "agents" || hoveredTier === "agents"
              ? "border-[#4b3fa8] dark:border-[#7c70e2]"
              : "border-border"
          )}
        >
          <div className="flex items-center justify-between mb-3">
            <div className="flex items-center gap-2">
              <span className="h-6 w-6 rounded-lg bg-[#4b3fa8]/12 dark:bg-[#7c70e2]/20 text-[#4b3fa8] dark:text-[#a89ff5] flex items-center justify-center">
                <Sparkles className="h-3.5 w-3.5" />
              </span>
              <span className="text-xs font-bold text-foreground">Multi-Agent Copilot</span>
            </div>
            <span className="rounded-full bg-[#166534]/12 dark:bg-[#2ea86f]/15 text-[#166534] dark:text-[#6ee7b7] px-2 py-0.5 font-mono text-[10px] font-semibold">
              EVIDENCE CITED
            </span>
          </div>

          <div className="grid grid-cols-3 gap-2">
            {[
              { name: "Repository", color: "#4b3fa8", darkColor: "#a89ff5", icon: GitBranch },
              { name: "Sprint", color: "#b4690e", darkColor: "#e09a3e", icon: ListChecks },
              { name: "Graph", color: "#1a48ba", darkColor: "#5482f4", icon: Network },
            ].map((agent, idx) => {
              const Icon = agent.icon;
              const active = step === idx;
              return (
                <motion.div
                  key={agent.name}
                  animate={
                    animateMotion
                      ? {
                          y: active ? -2 : 0,
                          borderColor: active ? agent.color : undefined,
                        }
                      : undefined
                  }
                  className="rounded-xl border border-border bg-secondary/50 px-2.5 py-2 flex items-center gap-2"
                >
                  <Icon className="h-3.5 w-3.5 shrink-0" style={{ color: agent.color }} />
                  <span className="text-[11px] font-semibold text-foreground truncate">
                    {agent.name}
                  </span>
                </motion.div>
              );
            })}
          </div>
        </motion.button>

        <div className="relative h-6 flex items-center justify-around px-10 pointer-events-none">
          <svg
            key={`up1-${uid}`}
            viewBox="0 0 240 24"
            className="w-full h-full overflow-visible"
          >
            {[40, 120, 200].map((x, idx) => (
              <g key={x}>
                <line
                  x1={x}
                  y1={24}
                  x2={x}
                  y2={0}
                  stroke="#1a48ba"
                  strokeOpacity={0.35}
                  strokeWidth={1.5}
                  strokeDasharray="3 3"
                  className={cn(animateMotion && "animate-graph-flow")}
                />
                {animateMotion && (
                  <motion.circle
                    cx={x}
                    r={2.5}
                    fill={["#1a48ba", "#b4690e", "#166534"][idx]}
                    animate={{ cy: [24, 0], opacity: [0, 1, 0] }}
                    transition={{ duration: 1.4, repeat: Infinity, delay: idx * 0.35 }}
                  />
                )}
              </g>
            ))}
          </svg>
        </div>

        <motion.button
          type="button"
          onMouseEnter={() => setHoveredTier("graph")}
          onMouseLeave={() => setHoveredTier(null)}
          onClick={() => onSelectFocus("graph")}
          animate={
            animateMotion
              ? {
                  y: hoveredTier === "graph" ? -3 : 0,
                  scale: hoveredTier === "graph" ? 1.015 : 1,
                }
              : undefined
          }
          transition={{ type: "spring", stiffness: 320, damping: 24 }}
          className={cn(
            "w-full text-left rounded-2xl border p-4 shadow-md transition-all relative overflow-hidden focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            "bg-[#1a48ba] text-[#f7f6f2] border-[#173c99]",
            (activeFocus === "graph" || hoveredTier === "graph") &&
              "ring-2 ring-[#5482f4]/50"
          )}
        >
          <div className="flex items-center justify-between mb-3">
            <div className="flex items-center gap-2">
              <Network className="h-4 w-4 text-[#c0d1fd]" />
              <span className="text-xs font-bold">Unified Engineering Graph</span>
            </div>
            <span className="rounded-full bg-white/15 px-2 py-0.5 font-mono text-[10px]">
              CODE • PRS • TICKETS
            </span>
          </div>

          <div className="relative h-20 rounded-xl bg-black/15 border border-white/10 px-3 flex items-center justify-between overflow-hidden">
            <svg viewBox="0 0 320 72" className="w-full h-full">
              {[
                { x1: 36, y1: 36, x2: 112, y2: 18, color: "#94b1fa" },
                { x1: 36, y1: 36, x2: 112, y2: 54, color: "#e09a3e" },
                { x1: 112, y1: 18, x2: 198, y2: 36, color: "#ffffff" },
                { x1: 112, y1: 54, x2: 198, y2: 36, color: "#6ee7b7" },
                { x1: 198, y1: 36, x2: 284, y2: 36, color: "#fca5a5" },
              ].map((edge, idx) => (
                <g key={idx}>
                  <line
                    x1={edge.x1}
                    y1={edge.y1}
                    x2={edge.x2}
                    y2={edge.y2}
                    stroke={edge.color}
                    strokeOpacity={0.55}
                    strokeWidth={1.6}
                    strokeDasharray="3 3"
                    className={cn(animateMotion && "animate-graph-flow")}
                  />
                  {animateMotion && (
                    <motion.circle
                      r={2.5}
                      fill={edge.color}
                      animate={{
                        cx: [edge.x1, edge.x2],
                        cy: [edge.y1, edge.y2],
                        opacity: [0, 1, 0],
                      }}
                      transition={{ duration: 1.6, repeat: Infinity, delay: idx * 0.25 }}
                    />
                  )}
                </g>
              ))}

              {[
                { cx: 36, cy: 36, fill: "#e09a3e", label: "Dev" },
                { cx: 112, cy: 18, fill: "#c0d1fd", label: "Commit" },
                { cx: 112, cy: 54, fill: "#6ee7b7", label: "PR" },
                { cx: 198, cy: 36, fill: "#ffffff", label: "File" },
                { cx: 284, cy: 36, fill: "#fca5a5", label: "Issue" },
              ].map((n, idx) => (
                <g key={n.label}>
                  <motion.circle
                    cx={n.cx}
                    cy={n.cy}
                    r={6.5}
                    fill={n.fill}
                    animate={animateMotion ? { scale: [1, 1.16, 1] } : undefined}
                    transition={{ duration: 2.2, repeat: Infinity, delay: idx * 0.3 }}
                  />
                  <text
                    x={n.cx}
                    y={n.cy + 16}
                    textAnchor="middle"
                    fill="rgba(255,255,255,0.82)"
                    fontSize="8"
                    fontFamily="monospace"
                  >
                    {n.label}
                  </text>
                </g>
              ))}
            </svg>
          </div>
        </motion.button>

        <div className="relative h-6 flex items-center justify-around px-10 pointer-events-none">
          <svg
            key={`up2-${uid}`}
            viewBox="0 0 240 24"
            className="w-full h-full overflow-visible"
          >
            {[60, 180].map((x, idx) => (
              <g key={x}>
                <line
                  x1={x}
                  y1={24}
                  x2={x}
                  y2={0}
                  stroke="#166534"
                  strokeOpacity={0.4}
                  strokeWidth={1.5}
                  strokeDasharray="3 3"
                  className={cn(animateMotion && "animate-graph-flow")}
                />
                {animateMotion && (
                  <motion.circle
                    cx={x}
                    r={2.5}
                    fill={idx === 0 ? "#1a48ba" : "#b4690e"}
                    animate={{ cy: [24, 0], opacity: [0, 1, 0] }}
                    transition={{ duration: 1.5, repeat: Infinity, delay: idx * 0.45 }}
                  />
                )}
              </g>
            ))}
          </svg>
        </div>

        <motion.button
          type="button"
          onMouseEnter={() => setHoveredTier("health")}
          onMouseLeave={() => setHoveredTier(null)}
          onClick={() => onSelectFocus("health")}
          animate={
            animateMotion
              ? {
                  y: hoveredTier === "health" ? -3 : 0,
                  scale: hoveredTier === "health" ? 1.015 : 1,
                }
              : undefined
          }
          transition={{ type: "spring", stiffness: 320, damping: 24 }}
          className={cn(
            "w-full text-left rounded-2xl border bg-secondary/75 dark:bg-card p-4 shadow-sm transition-colors relative overflow-hidden focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            activeFocus === "health" || hoveredTier === "health"
              ? "border-[#166534] dark:border-[#2ea86f]"
              : "border-border"
          )}
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <span className="inline-flex items-center gap-1.5 rounded-lg bg-card border border-border px-2.5 py-1 text-[11px] font-semibold text-foreground">
                <Github className="h-3.5 w-3.5" />
                GitHub
              </span>
              <span className="inline-flex items-center gap-1.5 rounded-lg bg-card border border-border px-2.5 py-1 text-[11px] font-semibold text-foreground">
                <CircleDot className="h-3.5 w-3.5 text-[#b4690e]" />
                Jira
              </span>
            </div>

            <div className="flex items-center gap-2 font-mono text-[10px] text-muted-foreground">
              <span className="inline-flex items-center gap-1">
                <Database className="h-3 w-3 text-[#1a48ba] dark:text-[#5482f4]" />
                History
              </span>
              <span>•</span>
              <span className="inline-flex items-center gap-1">
                <Network className="h-3 w-3 text-[#4b3fa8] dark:text-[#988ef0]" />
                Links
              </span>
              <span>•</span>
              <span className="inline-flex items-center gap-1">
                <Layers className="h-3 w-3 text-[#0e6e7d] dark:text-[#2fa4b6]" />
                Context
              </span>
              <span
                className={cn(
                  "ml-1 h-2 w-2 rounded-full",
                  allOk ? "bg-[#166534] dark:bg-[#2ea86f]" : "bg-[#b4690e]"
                )}
              />
            </div>
          </div>

          <div className="mt-2.5 flex items-center gap-2 text-[10px] font-mono text-muted-foreground">
            <GitCommit className="h-3 w-3 text-[#4b3fa8]" />
            <span>Commits</span>
            <span>•</span>
            <GitPullRequest className="h-3 w-3 text-[#166534]" />
            <span>Pull Requests</span>
            <span>•</span>
            <span>Issues</span>
          </div>
        </motion.button>
      </div>
    </div>
  );
}
