"use client";

import { useEffect, useId, useState } from "react";
import { motion, useReducedMotion } from "framer-motion";
import {
  CircleDot,
  FileCode2,
  GitBranch,
  GitCommit,
  GitPullRequest,
  Network,
  Pause,
  Play,
  UserRound,
} from "lucide-react";
import { cn } from "@/lib/utils";

export interface SchemaNodeDef {
  label: "Project" | "Developer" | "Commit" | "PullRequest" | "Branch" | "File" | "Issue";
  color: string;
  icon: typeof Network;
  x: number;
  y: number;
  driftPhase: number;
}

export interface SchemaEdgeDef {
  from: SchemaNodeDef["label"];
  to: SchemaNodeDef["label"];
  type: string;
  color: string;
  curve: number;
}

export const GRAPH_SCHEMA_NODES: SchemaNodeDef[] = [
  { label: "Project", color: "#b4690e", icon: Network, x: 50, y: 50, driftPhase: 0 },
  { label: "Developer", color: "#1a48ba", icon: UserRound, x: 50, y: 15, driftPhase: 0.5 },
  { label: "Commit", color: "#4b3fa8", icon: GitCommit, x: 19, y: 36, driftPhase: 1.0 },
  { label: "File", color: "#4b5563", icon: FileCode2, x: 20, y: 76, driftPhase: 1.5 },
  { label: "PullRequest", color: "#166534", icon: GitPullRequest, x: 81, y: 36, driftPhase: 2.0 },
  { label: "Branch", color: "#0e6e7d", icon: GitBranch, x: 80, y: 76, driftPhase: 2.5 },
  { label: "Issue", color: "#b8432f", icon: CircleDot, x: 50, y: 86, driftPhase: 3.0 },
];

export const GRAPH_SCHEMA_EDGES: SchemaEdgeDef[] = [
  { from: "Developer", to: "Commit", type: "AUTHORED", color: "#1a48ba", curve: -8 },
  { from: "Developer", to: "PullRequest", type: "CREATED_PR", color: "#166534", curve: 8 },
  { from: "Commit", to: "Project", type: "BELONGS_TO", color: "#b4690e", curve: -6 },
  { from: "PullRequest", to: "Project", type: "BELONGS_TO", color: "#b4690e", curve: 6 },
  { from: "Commit", to: "File", type: "MODIFIED", color: "#4b3fa8", curve: -7 },
  { from: "PullRequest", to: "Branch", type: "TARGETS_BRANCH", color: "#0e6e7d", curve: 7 },
  { from: "Commit", to: "Issue", type: "REFERENCES", color: "#b8432f", curve: 9 },
  { from: "PullRequest", to: "Issue", type: "REFERENCES", color: "#b8432f", curve: -9 },
  { from: "Issue", to: "Project", type: "BELONGS_TO", color: "#b4690e", curve: 0 },
];

function buildBezierPath(x1: number, y1: number, x2: number, y2: number, curve: number) {
  const mx = (x1 + x2) / 2;
  const my = (y1 + y2) / 2;
  const dx = x2 - x1;
  const dy = y2 - y1;
  const len = Math.hypot(dx, dy) || 1;
  const cx = mx + (-dy / len) * curve;
  const cy = my + (dx / len) * curve;
  return { d: `M ${x1} ${y1} Q ${cx} ${cy} ${x2} ${y2}`, cx, cy };
}

export function SchemaGraphPreview({
  paused = false,
  highlighted = false,
  onTogglePause,
}: {
  paused?: boolean;
  highlighted?: boolean;
  onTogglePause?: () => void;
}) {
  const uid = useId().replace(/:/g, "");
  const filterId = `graph-glow-${uid}`;
  const prefersReduced = useReducedMotion();
  const [selectedLabel, setSelectedLabel] = useState<SchemaNodeDef["label"]>("Commit");
  const [autoCycle, setAutoCycle] = useState(true);

  const animateMotion = !prefersReduced && !paused;

  useEffect(() => {
    if (!animateMotion || !autoCycle) return;
    const labels = GRAPH_SCHEMA_NODES.map((n) => n.label);
    const id = setInterval(() => {
      setSelectedLabel((curr) => labels[(labels.indexOf(curr) + 1) % labels.length]);
    }, 2800);
    return () => clearInterval(id);
  }, [animateMotion, autoCycle]);

  const activeNode =
    GRAPH_SCHEMA_NODES.find((n) => n.label === selectedLabel) ?? GRAPH_SCHEMA_NODES[0];

  const connectedEdges = GRAPH_SCHEMA_EDGES.filter(
    (e) => e.from === selectedLabel || e.to === selectedLabel
  );

  const connectedLabels = new Set<string>([
    selectedLabel,
    ...connectedEdges.flatMap((e) => [e.from, e.to]),
  ]);

  const selectNode = (label: SchemaNodeDef["label"]) => {
    setAutoCycle(false);
    setSelectedLabel(label);
  };

  return (
    <div
      className={cn(
        "relative rounded-2xl border bg-card overflow-hidden shadow-sm transition-all duration-300",
        highlighted ? "border-primary ring-2 ring-primary/20" : "border-border"
      )}
    >
      <div
        className="pointer-events-none absolute inset-0 transition-all duration-700 opacity-70 dark:opacity-50"
        style={{
          background: `radial-gradient(circle at ${activeNode.x}% ${activeNode.y}%, ${activeNode.color}16, transparent 54%)`,
        }}
      />

      <div className="relative z-10 flex items-center justify-between px-5 pt-4">
        <div className="flex items-center gap-2.5">
          <span
            className="h-2.5 w-2.5 rounded-full transition-colors duration-300"
            style={{ backgroundColor: activeNode.color }}
          />
          <span className="text-xs font-bold tracking-tight text-foreground">
            Knowledge Graph
          </span>
          <span
            className="rounded-full px-2 py-0.5 font-mono text-[10px] font-semibold"
            style={{ backgroundColor: `${activeNode.color}18`, color: activeNode.color }}
          >
            :{activeNode.label}
          </span>
        </div>

        {onTogglePause && (
          <button
            type="button"
            onClick={onTogglePause}
            aria-label={paused ? "Play animations" : "Pause animations"}
            className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-secondary/70 px-2.5 py-1 text-[11px] font-medium text-muted-foreground hover:text-foreground transition-colors"
          >
            {paused ? <Play className="h-3 w-3" /> : <Pause className="h-3 w-3" />}
            <span>{paused ? "Play" : "Pause"}</span>
          </button>
        )}
      </div>

      <div className="relative w-full h-[290px] sm:h-[320px] select-none">
        <svg
          className="absolute inset-0 w-full h-full pointer-events-none"
          viewBox="0 0 100 100"
          preserveAspectRatio="none"
        >
          <defs>
            <filter id={filterId} x="-25%" y="-25%" width="150%" height="150%">
              <feGaussianBlur stdDeviation="0.45" result="blur" />
              <feMerge>
                <feMergeNode in="blur" />
                <feMergeNode in="SourceGraphic" />
              </feMerge>
            </filter>
          </defs>

          {GRAPH_SCHEMA_EDGES.map((edge, idx) => {
            const fromNode = GRAPH_SCHEMA_NODES.find((n) => n.label === edge.from)!;
            const toNode = GRAPH_SCHEMA_NODES.find((n) => n.label === edge.to)!;
            const isHighlighted =
              edge.from === selectedLabel || edge.to === selectedLabel;
            const { d, cx, cy } = buildBezierPath(
              fromNode.x,
              fromNode.y,
              toNode.x,
              toNode.y,
              edge.curve
            );

            return (
              <g key={`${edge.from}-${edge.to}-${edge.type}`}>
                <motion.path
                  d={d}
                  fill="none"
                  stroke={isHighlighted ? edge.color : "currentColor"}
                  strokeOpacity={isHighlighted ? 0.72 : 0.16}
                  strokeWidth={isHighlighted ? 0.55 : 0.25}
                  strokeDasharray={isHighlighted ? "2.2 1.6" : undefined}
                  className={cn(
                    "text-muted-foreground transition-colors duration-300",
                    animateMotion && isHighlighted && "animate-graph-flow"
                  )}
                  initial={prefersReduced ? false : { pathLength: 0, opacity: 0 }}
                  animate={{ pathLength: 1, opacity: 1 }}
                  transition={{ duration: 0.7, delay: idx * 0.04, ease: "easeOut" }}
                  filter={isHighlighted ? `url(#${filterId})` : undefined}
                />

                {animateMotion && isHighlighted && (
                  <motion.circle
                    r={1.0}
                    fill={edge.color}
                    animate={{
                      cx: [fromNode.x, cx, toNode.x],
                      cy: [fromNode.y, cy, toNode.y],
                      opacity: [0, 1, 1, 0],
                    }}
                    transition={{
                      duration: 1.65,
                      repeat: Infinity,
                      delay: idx * 0.15,
                      ease: "easeInOut",
                    }}
                  />
                )}
              </g>
            );
          })}
        </svg>

        {GRAPH_SCHEMA_NODES.map((node) => {
          const Icon = node.icon;
          const isSelected = node.label === selectedLabel;
          const isConnected = connectedLabels.has(node.label);

          return (
            <div
              key={node.label}
              style={{ left: `${node.x}%`, top: `${node.y}%` }}
              className="absolute -translate-x-1/2 -translate-y-1/2"
            >
              <motion.button
                type="button"
                onClick={() => selectNode(node.label)}
                animate={
                  animateMotion
                    ? {
                        y: [0, -3.5, 0, 2.5, 0],
                        scale: isSelected ? 1.07 : 1,
                      }
                    : { y: 0, scale: isSelected ? 1.05 : 1 }
                }
                transition={
                  animateMotion
                    ? {
                        y: {
                          duration: 4.2,
                          repeat: Infinity,
                          delay: node.driftPhase,
                          ease: "easeInOut",
                        },
                        scale: { type: "spring", stiffness: 360, damping: 24 },
                      }
                    : { duration: 0.2 }
                }
                whileHover={prefersReduced ? undefined : { scale: 1.1 }}
                whileTap={prefersReduced ? undefined : { scale: 0.96 }}
                style={{ borderColor: isSelected ? node.color : undefined }}
                className={cn(
                  "relative flex items-center gap-2 rounded-xl border px-3 py-1.5 text-xs font-semibold shadow-sm transition-all duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                  isSelected
                    ? "bg-card text-foreground shadow-md z-20"
                    : isConnected
                    ? "bg-card/95 text-foreground border-border z-10"
                    : "bg-card/60 text-muted-foreground border-border/60 opacity-45 z-0"
                )}
              >
                {animateMotion && isSelected && (
                  <motion.span
                    className="absolute -inset-1 rounded-xl border pointer-events-none"
                    style={{ borderColor: node.color }}
                    initial={{ opacity: 0.65, scale: 0.98 }}
                    animate={{ opacity: 0, scale: 1.18 }}
                    transition={{ duration: 1.4, repeat: Infinity, ease: "easeOut" }}
                  />
                )}
                <span
                  className="flex h-5 w-5 items-center justify-center rounded-md shrink-0"
                  style={{ backgroundColor: `${node.color}1c`, color: node.color }}
                >
                  <Icon className="h-3 w-3" />
                </span>
                <span className="text-[11px] sm:text-xs">{node.label}</span>
              </motion.button>
            </div>
          );
        })}
      </div>
    </div>
  );
}
