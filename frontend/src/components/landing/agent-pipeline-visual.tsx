"use client";

import { useEffect, useId, useState } from "react";
import { motion, useReducedMotion } from "framer-motion";
import {
  GitBranch,
  Github,
  Layers,
  ListChecks,
  Network,
  Sparkles,
} from "lucide-react";
import { cn } from "@/lib/utils";

const AGENTS = [
  { name: "Repository", color: "#4b3fa8", icon: GitBranch, y: 22 },
  { name: "Sprint", color: "#b4690e", icon: ListChecks, y: 50 },
  { name: "Graph", color: "#1a48ba", icon: Network, y: 78 },
];

export function AgentPipelineVisual({
  paused = false,
  highlighted = false,
}: {
  paused?: boolean;
  highlighted?: boolean;
}) {
  const uid = useId().replace(/:/g, "");
  const gradId = `agent-grad-${uid}`;
  const prefersReduced = useReducedMotion();
  const [pulseStep, setPulseStep] = useState(0);

  const animateMotion = !prefersReduced && !paused;

  useEffect(() => {
    if (!animateMotion) return;
    const id = setInterval(() => {
      setPulseStep((s) => (s + 1) % 3);
    }, 1800);
    return () => clearInterval(id);
  }, [animateMotion]);

  return (
    <div
      className={cn(
        "relative h-full rounded-2xl border bg-card p-5 flex flex-col justify-between overflow-hidden shadow-sm transition-all duration-300",
        highlighted ? "border-primary ring-2 ring-primary/20" : "border-border"
      )}
    >
      <div className="relative z-10 flex items-center justify-between mb-3">
        <div className="flex items-center gap-2">
          <span className="h-2.5 w-2.5 rounded-full bg-primary" />
          <span className="text-xs font-bold tracking-tight text-foreground">
            Multi-Agent Flow
          </span>
        </div>
        <span className="rounded-full bg-primary/10 text-primary px-2.5 py-0.5 font-mono text-[10px] font-semibold">
          3× PARALLEL
        </span>
      </div>

      <div className="relative flex-1 min-h-[215px] grid grid-cols-12 gap-2.5 items-center">
        <svg
          className="hidden sm:block absolute inset-0 w-full h-full pointer-events-none"
          viewBox="0 0 100 100"
          preserveAspectRatio="none"
        >
          <defs>
            <linearGradient id={gradId} x1="0%" y1="0%" x2="100%" y2="0%">
              <stop offset="0%" stopColor="#1a48ba" />
              <stop offset="100%" stopColor="#166534" />
            </linearGradient>
          </defs>

          {[
            { d: "M 18 35 C 26 35, 29 50, 34 50", sy: 35, color: "#1a48ba" },
            { d: "M 18 65 C 26 65, 29 50, 34 50", sy: 65, color: "#b4690e" },
          ].map((edge, i) => (
            <g key={`in-${i}`}>
              <path
                d={edge.d}
                fill="none"
                stroke={edge.color}
                strokeOpacity={0.5}
                strokeWidth={0.6}
                strokeDasharray="2.2 1.6"
                className={cn(animateMotion && "animate-graph-flow")}
              />
              {animateMotion && (
                <motion.circle
                  r={1.05}
                  fill={edge.color}
                  animate={{
                    cx: [18, 26, 34],
                    cy: [edge.sy, (edge.sy + 50) / 2, 50],
                    opacity: [0, 1, 0],
                  }}
                  transition={{
                    duration: 1.4,
                    repeat: Infinity,
                    delay: i * 0.35,
                    ease: "easeInOut",
                  }}
                />
              )}
            </g>
          ))}

          {AGENTS.map((agent, i) => {
            const fanPath = `M 34 50 C 40 50, 42 ${agent.y}, 47 ${agent.y}`;
            const mergePath = `M 72 ${agent.y} C 77 ${agent.y}, 79 50, 84 50`;

            return (
              <g key={agent.name}>
                <path
                  d={fanPath}
                  fill="none"
                  stroke={agent.color}
                  strokeOpacity={0.55}
                  strokeWidth={0.6}
                  strokeDasharray="2.4 1.6"
                  className={cn(animateMotion && "animate-graph-flow")}
                />
                <path
                  d={mergePath}
                  fill="none"
                  stroke={agent.color}
                  strokeOpacity={0.55}
                  strokeWidth={0.6}
                  strokeDasharray="2.4 1.6"
                  className={cn(animateMotion && "animate-graph-flow")}
                />

                {animateMotion && (
                  <>
                    <motion.circle
                      r={1.0}
                      fill={agent.color}
                      animate={{
                        cx: [34, 41, 47],
                        cy: [50, (50 + agent.y) / 2, agent.y],
                        opacity: [0, 1, 0],
                      }}
                      transition={{
                        duration: 1.25,
                        repeat: Infinity,
                        delay: i * 0.2,
                        ease: "easeInOut",
                      }}
                    />
                    <motion.circle
                      r={1.0}
                      fill={agent.color}
                      animate={{
                        cx: [72, 78, 84],
                        cy: [agent.y, (agent.y + 50) / 2, 50],
                        opacity: [0, 1, 0],
                      }}
                      transition={{
                        duration: 1.25,
                        repeat: Infinity,
                        delay: 0.4 + i * 0.2,
                        ease: "easeInOut",
                      }}
                    />
                  </>
                )}
              </g>
            );
          })}
        </svg>

        <div className="col-span-3 sm:col-span-2 flex flex-col gap-3 relative z-10">
          {[
            { label: "GitHub", icon: Github, color: "#1a48ba" },
            { label: "Jira", icon: Layers, color: "#b4690e" },
          ].map((item, idx) => {
            const Icon = item.icon;
            return (
              <motion.div
                key={item.label}
                animate={
                  animateMotion
                    ? {
                        y: [0, -2.5, 0],
                        borderColor: pulseStep === 0 ? item.color : undefined,
                      }
                    : undefined
                }
                transition={{
                  y: { duration: 3, repeat: Infinity, delay: idx * 0.4, ease: "easeInOut" },
                }}
                className="rounded-xl border border-border bg-secondary/40 px-2.5 py-2.5 flex flex-col items-center gap-1 shadow-xs"
              >
                <Icon className="h-4 w-4" style={{ color: item.color }} />
                <span className="text-[11px] font-semibold text-foreground">{item.label}</span>
              </motion.div>
            );
          })}
        </div>

        <div className="col-span-2 flex justify-center relative z-10">
          <motion.div
            animate={animateMotion ? { scale: [1, 1.07, 1] } : undefined}
            transition={{ duration: 2, repeat: Infinity, ease: "easeInOut" }}
            className="relative h-11 w-11 rounded-2xl border border-primary/50 bg-card flex items-center justify-center shadow-sm"
          >
            {animateMotion && (
              <motion.span
                className="absolute -inset-1 rounded-2xl border border-primary/40 pointer-events-none"
                animate={{ opacity: [0.6, 0], scale: [0.95, 1.24] }}
                transition={{ duration: 1.7, repeat: Infinity, ease: "easeOut" }}
              />
            )}
            <Network className="h-4 w-4 text-primary" />
          </motion.div>
        </div>

        <div className="col-span-4 sm:col-span-5 space-y-2 relative z-10">
          {AGENTS.map((agent, idx) => {
            const Icon = agent.icon;
            const lit = pulseStep === 1;
            return (
              <motion.div
                key={agent.name}
                animate={
                  animateMotion
                    ? {
                        x: lit ? [0, 3, 0] : 0,
                        borderColor: lit ? agent.color : undefined,
                      }
                    : undefined
                }
                transition={{ duration: 1.2, delay: idx * 0.12 }}
                className="rounded-xl border border-border bg-secondary/40 px-3 py-2 flex items-center gap-2.5 shadow-xs"
              >
                <span
                  className="h-6 w-6 rounded-lg flex items-center justify-center shrink-0"
                  style={{ backgroundColor: `${agent.color}1c`, color: agent.color }}
                >
                  <Icon className="h-3.5 w-3.5" />
                </span>
                <span className="text-xs font-semibold text-foreground truncate">{agent.name}</span>
              </motion.div>
            );
          })}
        </div>

        <div className="col-span-3 flex justify-end relative z-10">
          <motion.div
            animate={
              animateMotion
                ? {
                    scale: pulseStep === 2 ? [1, 1.05, 1] : 1,
                    borderColor: pulseStep === 2 ? "#166534" : undefined,
                  }
                : undefined
            }
            transition={{ duration: 1.3 }}
            className="relative rounded-xl border border-border bg-secondary/40 px-3.5 py-3 flex flex-col items-center gap-1.5 shadow-sm"
          >
            {animateMotion && pulseStep === 2 && (
              <motion.span
                className="absolute -inset-1 rounded-xl border border-[#166534]/50 pointer-events-none"
                animate={{ opacity: [0.6, 0], scale: [0.96, 1.18] }}
                transition={{ duration: 1.3, repeat: Infinity, ease: "easeOut" }}
              />
            )}
            <Sparkles className="h-4 w-4 text-[#166534] dark:text-[#2ea86f]" />
            <span className="text-[11px] font-bold text-foreground">Copilot</span>
          </motion.div>
        </div>
      </div>

      <div className="relative z-10 pt-3 border-t border-border flex items-center justify-between text-[11px] text-muted-foreground">
        <span>Plain-English Engineering Q&amp;A</span>
        <span className="font-mono font-semibold text-[#166534] dark:text-[#6ee7b7]">Source-Backed</span>
      </div>
    </div>
  );
}
