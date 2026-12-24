"use client";

import { useEffect, useState } from "react";
import { Monitor, Moon, Sun } from "lucide-react";
import { cn } from "@/lib/utils";

type ThemeMode = "light" | "dark" | "system";

const STORAGE_KEY = "agentgraph-theme";

function applyTheme(mode: ThemeMode) {
  if (typeof window === "undefined") return;
  const prefersDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
  const isDark = mode === "dark" || (mode === "system" && prefersDark);
  document.documentElement.classList.toggle("dark", isDark);
}

export function ThemeToggle({ compact = false }: { compact?: boolean }) {
  const [mode, setMode] = useState<ThemeMode>("system");
  const [mounted, setMounted] = useState(false);

  useEffect(() => {
    setMounted(true);
    try {
      const saved = localStorage.getItem(STORAGE_KEY) as ThemeMode | null;
      if (saved === "light" || saved === "dark" || saved === "system") {
        setMode(saved);
        applyTheme(saved);
      } else {
        applyTheme("system");
      }
    } catch {
      applyTheme("system");
    }

    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const handleChange = () => {
      try {
        const current = (localStorage.getItem(STORAGE_KEY) as ThemeMode | null) ?? "system";
        if (current === "system") applyTheme("system");
      } catch {
        applyTheme("system");
      }
    };
    mq.addEventListener("change", handleChange);
    return () => mq.removeEventListener("change", handleChange);
  }, []);

  const selectMode = (next: ThemeMode) => {
    setMode(next);
    try {
      localStorage.setItem(STORAGE_KEY, next);
    } catch {
      // Ignore storage failures in restricted contexts
    }
    applyTheme(next);
  };

  if (!mounted) {
    return (
      <div
        className={cn(
          "inline-flex items-center rounded-lg border border-border/80 bg-muted/50 p-0.5",
          compact ? "h-8 w-[88px]" : "h-8 w-[104px]"
        )}
        aria-hidden="true"
      />
    );
  }

  const options: { value: ThemeMode; label: string; icon: typeof Sun }[] = [
    { value: "light", label: "Light mode", icon: Sun },
    { value: "system", label: "System theme", icon: Monitor },
    { value: "dark", label: "Dark mode", icon: Moon },
  ];

  return (
    <div
      role="group"
      aria-label="Color theme"
      className="inline-flex items-center rounded-lg border border-border/80 bg-muted/50 p-0.5"
    >
      {options.map((opt) => {
        const Icon = opt.icon;
        const active = mode === opt.value;
        return (
          <button
            key={opt.value}
            type="button"
            onClick={() => selectMode(opt.value)}
            aria-label={opt.label}
            aria-pressed={active}
            title={opt.label}
            className={cn(
              "inline-flex items-center justify-center rounded-md transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
              compact ? "h-6 w-7" : "h-7 w-8",
              active
                ? "bg-background text-foreground shadow-sm"
                : "text-muted-foreground hover:text-foreground"
            )}
          >
            <Icon className="h-3.5 w-3.5" />
          </button>
        );
      })}
    </div>
  );
}
