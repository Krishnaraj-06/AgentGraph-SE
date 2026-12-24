"use client";

import { useEffect, useId, useState } from "react";
import Link from "next/link";
import Cookies from "js-cookie";
import { motion, useReducedMotion } from "framer-motion";
import {
  ArrowRight,
  CheckCircle2,
  Database,
  Layers,
  Network,
  RefreshCw,
  Server,
  XCircle,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/lib/store";
import type { HealthResponse } from "@/types";
import type { OverviewStats } from "@/lib/overview-api";
import type { CopilotProjectContext } from "@/lib/copilot-api";

export interface LiveConnectionState {
  health: HealthResponse | null;
  healthLoading: boolean;
  healthError: boolean;
  hasSession: boolean;
  overview: OverviewStats | null;
  contexts: CopilotProjectContext[];
  workspaceLoading: boolean;
  refresh: () => void;
}

export function useLiveCodebaseConnection(): LiveConnectionState {
  const { workspace, user } = useAuthStore();
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [healthLoading, setHealthLoading] = useState(true);
  const [healthError, setHealthError] = useState(false);

  const [hasSession, setHasSession] = useState(false);
  const [overview, setOverview] = useState<OverviewStats | null>(null);
  const [contexts, setContexts] = useState<CopilotProjectContext[]>([]);
  const [workspaceLoading, setWorkspaceLoading] = useState(false);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    let active = true;
    setHealthLoading(true);
    setHealthError(false);

    fetch("/api/v1/health", { cache: "no-store" })
      .then(async (res) => {
        if (!res.ok) throw new Error("Health check failed");
        return (await res.json()) as HealthResponse;
      })
      .then((data) => {
        if (!active) return;
        setHealth(data);
        setHealthError(false);
      })
      .catch(() => {
        if (!active) return;
        setHealth(null);
        setHealthError(true);
      })
      .finally(() => {
        if (active) setHealthLoading(false);
      });

    return () => {
      active = false;
    };
  }, [tick]);

  useEffect(() => {
    const token = Cookies.get("access_token");
    if (!token || !workspace?.slug) {
      setHasSession(false);
      setOverview(null);
      setContexts([]);
      return;
    }

    let active = true;
    setHasSession(true);
    setWorkspaceLoading(true);

    const headers = { Authorization: `Bearer ${token}` };

    Promise.all([
      fetch(`/api/v1/workspaces/${workspace.slug}/overview`, { headers, cache: "no-store" }).then(
        async (r) => (r.ok ? ((await r.json()) as OverviewStats) : null)
      ),
      fetch(`/api/v1/workspaces/${workspace.slug}/copilot/context`, {
        headers,
        cache: "no-store",
      }).then(async (r) => (r.ok ? ((await r.json()) as CopilotProjectContext[]) : [])),
    ])
      .then(([ov, ctx]) => {
        if (!active) return;
        if (!ov && ctx.length === 0) {
          setOverview(null);
          setContexts([]);
          return;
        }
        setOverview(ov);
        setContexts(ctx);
      })
      .catch(() => {
        if (!active) return;
        setOverview(null);
        setContexts([]);
      })
      .finally(() => {
        if (active) setWorkspaceLoading(false);
      });

    return () => {
      active = false;
    };
  }, [workspace?.slug, user?.id, tick]);

  return {
    health,
    healthLoading,
    healthError,
    hasSession,
    overview,
    contexts,
    workspaceLoading,
    refresh: () => setTick((t) => t + 1),
  };
}

const STORE_META: Record<
  string,
  { label: string; color: string; icon: typeof Database; y: number }
> = {
  postgres: { label: "Project Data", color: "#1a48ba", icon: Database, y: 20 },
  neo4j: { label: "Graph Engine", color: "#4b3fa8", icon: Network, y: 50 },
  qdrant: { label: "Semantic Store", color: "#0e6e7d", icon: Layers, y: 80 },
};

export function LiveWorkspacePanel({
  connection,
  paused = false,
  highlighted = false,
}: {
  connection: LiveConnectionState;
  paused?: boolean;
  highlighted?: boolean;
}) {
  const uid = useId().replace(/:/g, "");
  const prefersReduced = useReducedMotion();
  const { workspace } = useAuthStore();
  const {
    health,
    healthLoading,
    healthError,
    hasSession,
    overview,
    contexts,
    refresh,
  } = connection;

  const [probeSeq, setProbeSeq] = useState(0);
  const animateMotion = !prefersReduced && !paused;

  const handleRefresh = () => {
    setProbeSeq((s) => s + 1);
    refresh();
  };

  const totalGraphNodes = contexts.reduce((sum, c) => sum + (c.graph_nodes_count || 0), 0);

  const serviceEntries = health
    ? Object.entries(health.services)
    : [
        ["postgres", healthLoading ? "checking" : "offline"],
        ["neo4j", healthLoading ? "checking" : "offline"],
        ["qdrant", healthLoading ? "checking" : "offline"],
      ];

  const overallOk =
    health !== null && Object.values(health.services).every((s) => s === "ok");

  return (
    <div
      className={cn(
        "relative h-full rounded-2xl border bg-card p-5 flex flex-col justify-between overflow-hidden shadow-sm transition-all duration-300",
        highlighted ? "border-[#166534] dark:border-[#2ea86f] ring-2 ring-[#166534]/20" : "border-border"
      )}
    >
      <div className="relative z-10 flex items-center justify-between mb-3">
        <div className="flex items-center gap-2">
          <span
            className={cn(
              "h-2.5 w-2.5 rounded-full",
              healthLoading ? "bg-[#b4690e]" : overallOk ? "bg-[#166534] dark:bg-[#2ea86f]" : "bg-[#b8432f]"
            )}
          />
          <span className="text-xs font-bold tracking-tight text-foreground">
            {hasSession && workspace ? workspace.name : "System Health"}
          </span>
        </div>

        <button
          type="button"
          onClick={handleRefresh}
          className="inline-flex items-center gap-1 rounded-lg border border-border bg-secondary/70 px-2.5 py-1 text-[11px] font-medium text-muted-foreground hover:text-foreground transition-colors"
        >
          <RefreshCw className={cn("h-3 w-3", healthLoading && "animate-spin")} />
          <span>Probe</span>
        </button>
      </div>

      <div className="relative flex-1 min-h-[215px] grid grid-cols-12 gap-2 items-center">
        <svg
          key={`${uid}-${probeSeq}`}
          className="absolute inset-0 w-full h-full pointer-events-none"
          viewBox="0 0 100 100"
          preserveAspectRatio="none"
        >
          {serviceEntries.map(([name, status], idx) => {
            const meta = STORE_META[name] ?? { y: 20 + idx * 30, color: "#1a48ba" };
            const isOk = status === "ok";
            const isChecking = status === "checking" || healthLoading;
            const strokeColor = isChecking ? "#b4690e" : isOk ? "#166534" : meta.color;
            const pathD = `M 28 50 C 37 50, 41 ${meta.y}, 49 ${meta.y}`;

            return (
              <g key={name}>
                <motion.path
                  d={pathD}
                  fill="none"
                  stroke={strokeColor}
                  strokeOpacity={isOk ? 0.65 : 0.4}
                  strokeWidth={0.6}
                  strokeDasharray="2.2 1.6"
                  className={cn(animateMotion && "animate-graph-flow")}
                  initial={prefersReduced ? false : { pathLength: 0 }}
                  animate={{ pathLength: 1 }}
                  transition={{ duration: 0.6, delay: idx * 0.08 }}
                />
                {animateMotion && (
                  <motion.circle
                    r={1.05}
                    fill={strokeColor}
                    animate={{
                      cx: [28, 39, 49],
                      cy: [50, (50 + meta.y) / 2, meta.y],
                      opacity: [0, 1, 0],
                    }}
                    transition={{
                      duration: isChecking ? 0.9 : 1.7,
                      repeat: Infinity,
                      delay: idx * 0.28,
                      ease: "easeInOut",
                    }}
                  />
                )}
              </g>
            );
          })}
        </svg>

        <div className="col-span-4 flex justify-center relative z-10">
          <motion.div
            animate={animateMotion ? { scale: [1, 1.05, 1] } : undefined}
            transition={{ duration: 2.2, repeat: Infinity, ease: "easeInOut" }}
            className="relative rounded-2xl border border-border bg-secondary/45 px-3.5 py-3 text-center shadow-sm"
          >
            {animateMotion && (
              <motion.span
                className={cn(
                  "absolute -inset-1.5 rounded-2xl border pointer-events-none",
                  overallOk ? "border-[#166534]/45" : "border-primary/40"
                )}
                animate={{ opacity: [0.6, 0], scale: [0.95, 1.18] }}
                transition={{ duration: 1.8, repeat: Infinity, ease: "easeOut" }}
              />
            )}
            <Server className="h-4 w-4 text-primary mx-auto mb-1" />
            <div className="font-mono text-[10px] font-bold text-foreground">API</div>
          </motion.div>
        </div>

        <div className="col-span-8 space-y-2 relative z-10">
          {serviceEntries.map(([name, status], idx) => {
            const meta = STORE_META[name] ?? {
              label: name,
              color: "#1a48ba",
              icon: Database,
            };
            const Icon = meta.icon;
            const isOk = status === "ok";
            const isChecking = status === "checking" || healthLoading;

            return (
              <motion.div
                key={`${name}-${probeSeq}`}
                initial={prefersReduced ? false : { opacity: 0, x: 8 }}
                animate={{ opacity: 1, x: 0 }}
                transition={{ delay: idx * 0.06, duration: 0.25 }}
                className="flex items-center justify-between rounded-xl border border-border bg-secondary/40 px-3 py-2 shadow-xs"
              >
                <div className="flex items-center gap-2">
                  <span
                    className="h-6 w-6 rounded-lg flex items-center justify-center"
                    style={{ backgroundColor: `${meta.color}1c`, color: meta.color }}
                  >
                    <Icon className="h-3.5 w-3.5" />
                  </span>
                  <span className="text-xs font-semibold text-foreground">{meta.label}</span>
                </div>

                <span
                  className={cn(
                    "inline-flex items-center gap-1 font-mono text-[10px] font-semibold",
                    isChecking
                      ? "text-[#b4690e]"
                      : isOk
                      ? "text-[#166534] dark:text-[#6ee7b7]"
                      : "text-muted-foreground"
                  )}
                >
                  {isChecking ? (
                    "..."
                  ) : isOk ? (
                    <CheckCircle2 className="h-3.5 w-3.5" />
                  ) : (
                    <XCircle className="h-3.5 w-3.5 text-[#b8432f]" />
                  )}
                  <span>{isChecking ? "probing" : isOk ? "ok" : healthError ? "offline" : status}</span>
                </span>
              </motion.div>
            );
          })}
        </div>
      </div>

      <div className="relative z-10 pt-3 border-t border-border flex items-center justify-between gap-2">
        {hasSession && workspace && overview ? (
          <>
            <div className="flex items-center gap-3 font-mono text-[11px] text-muted-foreground">
              <span>{overview.total_commits} commits</span>
              <span>{totalGraphNodes} nodes</span>
            </div>
            <Button asChild size="sm" variant="ghost" className="h-7 px-2 text-xs gap-1 text-primary">
              <Link href={`/${workspace.slug}/overview`}>
                <span>Open</span>
                <ArrowRight className="h-3 w-3" />
              </Link>
            </Button>
          </>
        ) : (
          <>
            <span className="font-mono text-[11px] text-muted-foreground">
              Tri-store sync
            </span>
            <Button asChild size="sm" variant="ghost" className="h-7 px-2 text-xs gap-1 text-primary">
              <Link href="/login">
                <span>Connect</span>
                <ArrowRight className="h-3 w-3" />
              </Link>
            </Button>
          </>
        )}
      </div>
    </div>
  );
}
