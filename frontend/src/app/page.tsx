"use client";

import { useRef, useState } from "react";
import Link from "next/link";
import {
  motion,
  useScroll,
  useSpring,
  useMotionValueEvent,
  useReducedMotion,
} from "framer-motion";
import {
  ArrowRight,
  ExternalLink,
  FolderKanban,
  GitBranch,
  MessageSquareCode,
  Settings,
  Zap,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/lib/store";
import { ThemeToggle } from "@/components/landing/theme-toggle";
import {
  ArchitectureStackHero,
  type TierFocus,
} from "@/components/landing/architecture-stack-hero";
import { SchemaGraphPreview } from "@/components/landing/schema-graph-preview";
import { AgentPipelineVisual } from "@/components/landing/agent-pipeline-visual";
import {
  LiveWorkspacePanel,
  useLiveCodebaseConnection,
} from "@/components/landing/live-workspace-panel";

const EASE_OUT: [number, number, number, number] = [0.22, 1, 0.36, 1];

export default function LandingPage() {
  const prefersReduced = useReducedMotion();
  const { workspace } = useAuthStore();
  const connection = useLiveCodebaseConnection();

  const [paused, setPaused] = useState(false);
  const [tierFocus, setTierFocus] = useState<TierFocus | null>(null);
  const [scrolled, setScrolled] = useState(false);

  const workflowRef = useRef<HTMLDivElement>(null);

  const { scrollY, scrollYProgress } = useScroll();
  const smoothProgress = useSpring(scrollYProgress, {
    stiffness: 180,
    damping: 28,
    restDelta: 0.001,
  });

  const { scrollYProgress: workflowProgress } = useScroll({
    target: workflowRef,
    offset: ["start 85%", "end 55%"],
  });
  const smoothWorkflow = useSpring(workflowProgress, {
    stiffness: 160,
    damping: 26,
  });

  useMotionValueEvent(scrollY, "change", (latest) => {
    const next = latest > 24;
    if (next !== scrolled) setScrolled(next);
  });

  const isSignedIn = connection.hasSession && !!workspace?.slug;
  const activeWorkspaceSlug = workspace?.slug ?? "";

  const allServicesOk =
    connection.health !== null &&
    Object.values(connection.health.services).every((v) => v === "ok");

  const workflowSteps = [
    {
      step: "01",
      title: "Connect",
      href: isSignedIn ? `/${activeWorkspaceSlug}/settings` : "/login",
      icon: Settings,
      color: "#1a48ba",
    },
    {
      step: "02",
      title: "Build Graph",
      href: isSignedIn ? `/${activeWorkspaceSlug}/projects` : "/login",
      icon: FolderKanban,
      color: "#b4690e",
    },
    {
      step: "03",
      title: "Explore",
      href: isSignedIn ? `/${activeWorkspaceSlug}/graph` : "/login",
      icon: GitBranch,
      color: "#4b3fa8",
    },
    {
      step: "04",
      title: "Ask Copilot",
      href: isSignedIn ? `/${activeWorkspaceSlug}/copilot` : "/login",
      icon: MessageSquareCode,
      color: "#166534",
    },
  ];

  return (
    <div className="min-h-screen bg-background text-foreground selection:bg-primary/20 overflow-x-hidden relative">
      {!prefersReduced && (
        <motion.div
          style={{ scaleX: smoothProgress }}
          className="fixed top-0 left-0 right-0 h-[2px] bg-primary origin-left z-[60] pointer-events-none"
        />
      )}

      <header
        className={cn(
          "sticky top-0 z-50 border-b transition-all duration-200",
          scrolled
            ? "bg-background/85 backdrop-blur-xl border-border shadow-xs"
            : "bg-transparent border-transparent"
        )}
      >
        <div
          className={cn(
            "max-w-7xl mx-auto px-4 sm:px-6 flex items-center justify-between transition-all duration-200",
            scrolled ? "h-14" : "h-16"
          )}
        >
          <Link href="/" className="flex items-center gap-2.5 group">
            <motion.div
              whileHover={prefersReduced ? undefined : { rotate: 8, scale: 1.06 }}
              transition={{ type: "spring", stiffness: 360, damping: 20 }}
              className="flex h-8 w-8 items-center justify-center rounded-xl bg-primary text-primary-foreground shadow-sm"
            >
              <Zap className="h-4 w-4" />
            </motion.div>
            <div className="flex items-center gap-1.5">
              <span className="font-bold text-sm sm:text-base tracking-tight">AgentGraph</span>
              <span className="rounded-full bg-primary/10 px-1.5 py-0.5 text-[10px] font-semibold text-primary">
                SE
              </span>
            </div>
          </Link>

          <nav className="hidden md:flex items-center gap-6 text-xs font-medium text-muted-foreground">
            <a href="#platform" className="hover:text-foreground transition-colors">
              Platform
            </a>
            <a href="#architecture" className="hover:text-foreground transition-colors">
              Live Systems
            </a>
            <a href="#workflow" className="hover:text-foreground transition-colors">
              Workflow
            </a>
          </nav>

          <div className="flex items-center gap-2.5">
            <ThemeToggle compact />

            {isSignedIn ? (
              <>
                <Button asChild variant="ghost" size="sm" className="hidden sm:inline-flex text-xs">
                  <Link href={`/${activeWorkspaceSlug}/copilot`}>Copilot</Link>
                </Button>
                <Button asChild size="sm" className="gap-1.5 text-xs">
                  <Link href={`/${activeWorkspaceSlug}/overview`}>
                    <span>{workspace?.slug}</span>
                    <ArrowRight className="h-3.5 w-3.5" />
                  </Link>
                </Button>
              </>
            ) : (
              <>
                <Button asChild variant="ghost" size="sm" className="text-xs">
                  <Link href="/login">Sign In</Link>
                </Button>
                <Button asChild size="sm" className="gap-1.5 text-xs">
                  <Link href="/register">
                    <span>Get Started</span>
                    <ArrowRight className="h-3.5 w-3.5" />
                  </Link>
                </Button>
              </>
            )}
          </div>
        </div>
      </header>

      <section id="platform" className="pt-10 pb-14 sm:pt-14 sm:pb-16 px-4 sm:px-6 max-w-7xl mx-auto">
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-10 lg:gap-8 items-center">
          <div className="lg:col-span-6">
            <motion.div
              initial={prefersReduced ? false : { opacity: 0, y: -8 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.35, ease: EASE_OUT }}
              className="inline-flex items-center gap-2 rounded-full border border-border bg-card px-3 py-1 text-[11px] mb-6 shadow-xs"
            >
              <span className="relative flex h-2 w-2">
                {!prefersReduced && allServicesOk && (
                  <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-[#2ea86f] opacity-75" />
                )}
                <span
                  className={cn(
                    "relative inline-flex rounded-full h-2 w-2",
                    connection.healthLoading
                      ? "bg-[#b4690e]"
                      : allServicesOk
                      ? "bg-[#166534] dark:bg-[#2ea86f]"
                      : "bg-[#b8432f]"
                  )}
                />
              </span>
              <span className="font-mono text-foreground">
                {connection.healthLoading
                  ? "Checking status"
                  : allServicesOk
                  ? "Live Workspace Ready"
                  : "Engineering Intelligence"}
              </span>
            </motion.div>

            <motion.h1
              initial={prefersReduced ? false : { opacity: 0, y: 14 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.45, delay: 0.05, ease: EASE_OUT }}
              className="text-4xl sm:text-5xl lg:text-[54px] font-bold tracking-tight leading-[1.06] text-foreground"
            >
              Every Commit, PR &amp; Issue.{" "}
              <span className="text-primary">Unified in One Graph.</span>
            </motion.h1>

            <motion.p
              initial={prefersReduced ? false : { opacity: 0, y: 12 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.45, delay: 0.12, ease: EASE_OUT }}
              className="mt-5 text-base text-muted-foreground max-w-lg leading-relaxed"
            >
              See how your code, pull requests, and Jira tickets connect—then ask plain-English
              questions to spot blockers, trace changes, and ship faster with verified answers.
            </motion.p>

            <motion.div
              initial={prefersReduced ? false : { opacity: 0, y: 12 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.45, delay: 0.18, ease: EASE_OUT }}
              className="mt-8 flex flex-wrap items-center gap-3"
            >
              {isSignedIn ? (
                <>
                  <Button asChild size="lg" className="h-11 px-6 rounded-xl shadow-sm">
                    <Link href={`/${activeWorkspaceSlug}/copilot`}>
                      <MessageSquareCode className="h-4 w-4" />
                      <span>Open AI Copilot</span>
                    </Link>
                  </Button>
                  <Button asChild variant="outline" size="lg" className="h-11 px-6 rounded-xl bg-card">
                    <Link href={`/${activeWorkspaceSlug}/graph`}>
                      <GitBranch className="h-4 w-4" />
                      <span>Graph Explorer</span>
                    </Link>
                  </Button>
                </>
              ) : (
                <>
                  <Button asChild size="lg" className="h-11 px-6 rounded-xl shadow-sm">
                    <Link href="/login">
                      <span>Sign In</span>
                      <ArrowRight className="h-4 w-4" />
                    </Link>
                  </Button>
                  <Button asChild variant="outline" size="lg" className="h-11 px-6 rounded-xl bg-card">
                    <Link href="/register">Create Workspace</Link>
                  </Button>
                </>
              )}
            </motion.div>
          </div>

          <motion.div
            initial={prefersReduced ? false : { opacity: 0, y: 18 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.5, delay: 0.15, ease: EASE_OUT }}
            className="lg:col-span-6"
          >
            <ArchitectureStackHero
              connection={connection}
              paused={paused}
              activeFocus={tierFocus}
              onSelectFocus={(focus) => setTierFocus((curr) => (curr === focus ? null : focus))}
            />
          </motion.div>
        </div>
      </section>

      <section id="architecture" className="pb-14 px-4 sm:px-6 max-w-7xl mx-auto space-y-4">
        <motion.div
          initial={prefersReduced ? false : { opacity: 0, y: 18 }}
          whileInView={{ opacity: 1, y: 0 }}
          viewport={{ once: true, amount: 0.15 }}
          transition={{ duration: 0.45, ease: EASE_OUT }}
        >
          <SchemaGraphPreview
            paused={paused}
            highlighted={tierFocus === "graph"}
            onTogglePause={() => setPaused((p) => !p)}
          />
        </motion.div>

        <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-stretch">
          <motion.div
            initial={prefersReduced ? false : { opacity: 0, y: 18 }}
            whileInView={{ opacity: 1, y: 0 }}
            viewport={{ once: true, amount: 0.15 }}
            transition={{ duration: 0.45, ease: EASE_OUT }}
            className="lg:col-span-7"
          >
            <AgentPipelineVisual paused={paused} highlighted={tierFocus === "agents"} />
          </motion.div>

          <motion.div
            initial={prefersReduced ? false : { opacity: 0, y: 18 }}
            whileInView={{ opacity: 1, y: 0 }}
            viewport={{ once: true, amount: 0.15 }}
            transition={{ duration: 0.45, delay: 0.08, ease: EASE_OUT }}
            className="lg:col-span-5"
          >
            <LiveWorkspacePanel
              connection={connection}
              paused={paused}
              highlighted={tierFocus === "health"}
            />
          </motion.div>
        </div>
      </section>

      <section id="workflow" className="py-12 border-t border-border px-4 sm:px-6">
        <div ref={workflowRef} className="max-w-7xl mx-auto relative">
          <div className="hidden lg:block absolute top-8 left-12 right-12 h-0.5 bg-border rounded-full overflow-hidden">
            {!prefersReduced && (
              <motion.div
                style={{ scaleX: smoothWorkflow }}
                className="h-full w-full bg-primary origin-left"
              />
            )}
          </div>

          <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 sm:gap-4 relative z-10">
            {workflowSteps.map((step, idx) => {
              const Icon = step.icon;
              return (
                <motion.div
                  key={step.step}
                  initial={prefersReduced ? false : { opacity: 0, y: 14 }}
                  whileInView={{ opacity: 1, y: 0 }}
                  viewport={{ once: true, amount: 0.2 }}
                  transition={{ duration: 0.35, delay: idx * 0.07, ease: EASE_OUT }}
                  whileHover={prefersReduced ? undefined : { y: -3 }}
                >
                  <Link
                    href={step.href}
                    className="group flex items-center justify-between rounded-2xl border border-border bg-card p-4 transition-colors hover:border-primary/40 shadow-xs"
                  >
                    <div className="flex items-center gap-3">
                      <span
                        className="h-9 w-9 rounded-xl flex items-center justify-center shrink-0 transition-transform duration-200 group-hover:scale-110"
                        style={{ backgroundColor: `${step.color}18`, color: step.color }}
                      >
                        <Icon className="h-4 w-4" />
                      </span>
                      <div>
                        <span className="font-mono text-[10px] text-muted-foreground block">
                          {step.step}
                        </span>
                        <span className="text-xs sm:text-sm font-semibold text-foreground">
                          {step.title}
                        </span>
                      </div>
                    </div>

                    <ArrowRight className="h-3.5 w-3.5 text-muted-foreground group-hover:text-primary transition-all duration-150 group-hover:translate-x-0.5 shrink-0" />
                  </Link>
                </motion.div>
              );
            })}
          </div>
        </div>
      </section>

      <footer className="border-t border-border py-7 px-4 sm:px-6 text-xs text-muted-foreground">
        <div className="max-w-7xl mx-auto flex flex-col sm:flex-row items-center justify-between gap-4">
          <div className="flex items-center gap-2">
            <div className="flex h-6 w-6 items-center justify-center rounded-lg bg-primary text-primary-foreground">
              <Zap className="h-3 w-3" />
            </div>
            <span className="font-semibold text-foreground">AgentGraph-SE</span>
          </div>

          <div className="flex flex-wrap items-center justify-center gap-4">
            <Link href="/login" className="hover:text-foreground transition-colors">
              Sign In
            </Link>
            <Link href="/register" className="hover:text-foreground transition-colors">
              Register
            </Link>
            <a
              href="http://localhost:7474"
              target="_blank"
              rel="noopener noreferrer"
              className="hover:text-foreground transition-colors inline-flex items-center gap-1"
            >
              Neo4j <ExternalLink className="h-3 w-3" />
            </a>
            <a
              href="http://localhost:6333/dashboard"
              target="_blank"
              rel="noopener noreferrer"
              className="hover:text-foreground transition-colors inline-flex items-center gap-1"
            >
              Qdrant <ExternalLink className="h-3 w-3" />
            </a>
            <a
              href="http://localhost:8000/api/docs"
              target="_blank"
              rel="noopener noreferrer"
              className="hover:text-foreground transition-colors inline-flex items-center gap-1"
            >
              API Docs <ExternalLink className="h-3 w-3" />
            </a>
          </div>
        </div>
      </footer>
    </div>
  );
}
