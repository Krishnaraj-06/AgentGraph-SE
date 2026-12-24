/**
 * Unified adaptive theme color system across Overview, Timeline, People, and Graph.
 * Uses CSS custom properties defined in globals.css so colors adapt seamlessly
 * between Light (Editorial Alabaster) and Dark (Matte Graphite) modes while
 * maintaining readable contrast.
 */

export interface ThemeAccentTokens {
  colorVar: string;
  softBgVar: string;
}

const THEME_ACCENT_VAR_MAP: Record<string, string> = {
  "face-verification": "cobalt",
  "qr-checkin": "teal",
  "faculty-dashboard-exports": "indigo",
  "student-portal": "plum",
  "ai-leave-analyzer": "amber",
  "auth-security": "crimson",
  "deployment-ci": "forest",
  dependencies: "slate",
  documentation: "steel",
  "knowledge-graph": "cobalt",
  "ai-copilot": "indigo",
  "integrations-sync": "teal",
  "backend-refactor": "forest",
  other: "neutral",
};

const FALLBACK_TOKENS = [
  "cobalt",
  "teal",
  "indigo",
  "forest",
  "plum",
  "amber",
  "crimson",
  "steel",
] as const;

export function getThemeAccent(themeId: string): ThemeAccentTokens {
  let token = THEME_ACCENT_VAR_MAP[themeId];
  if (!token) {
    let hash = 0;
    for (let i = 0; i < themeId.length; i += 1) {
      hash = (hash * 31 + themeId.charCodeAt(i)) >>> 0;
    }
    token = FALLBACK_TOKENS[hash % FALLBACK_TOKENS.length];
  }
  return {
    colorVar: `var(--theme-${token})`,
    softBgVar: `var(--theme-${token}-soft)`,
  };
}
