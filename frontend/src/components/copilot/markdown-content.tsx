"use client";

import React, { useState } from "react";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  Copy,
  ExternalLink,
  Flame,
  GitPullRequest,
  HelpCircle,
  Sparkles,
} from "lucide-react";
import { cn } from "@/lib/utils";

interface MarkdownContentProps {
  content: string;
  className?: string;
  workspaceSlug?: string;
  projectId?: string;
}

interface ListEntry {
  indent: number;
  text: string;
}

type Block =
  | { type: "header"; level: number; text: string }
  | { type: "hr" }
  | { type: "code"; language: string; code: string }
  | { type: "list"; items: ListEntry[]; ordered: boolean }
  | { type: "table"; headers: string[]; rows: string[][] }
  | { type: "blockquote"; text: string }
  | { type: "paragraph"; text: string };

export function MarkdownContent({ content, className }: MarkdownContentProps) {
  const blocks = parseMarkdownBlocks(content);

  return (
    <div className={cn("space-y-3 text-[13.5px] leading-relaxed text-foreground/90", className)}>
      {blocks.map((block, idx) => (
        <BlockRenderer key={idx} block={block} />
      ))}
    </div>
  );
}

function splitTableRow(line: string): string[] {
  // Respect escaped pipes \| inside Markdown table cells
  const trimmed = line.trim().replace(/^\|/, "").replace(/\|$/, "");
  const cells: string[] = [];
  let current = "";
  for (let idx = 0; idx < trimmed.length; idx++) {
    const ch = trimmed[idx];
    if (ch === "\\" && trimmed[idx + 1] === "|") {
      current += "|";
      idx++;
    } else if (ch === "|") {
      cells.push(current.trim());
      current = "";
    } else {
      current += ch;
    }
  }
  cells.push(current.trim());
  return cells;
}

function isTableSeparatorLine(line: string | undefined): boolean {
  if (!line || !line.includes("|")) return false;
  const cells = splitTableRow(line);
  return cells.length > 0 && cells.every((c) => /^:?-{2,}:?$/.test(c));
}

function parseMarkdownBlocks(markdown: string): Block[] {
  const lines = markdown.split("\n");
  const blocks: Block[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();

    if (!trimmed) {
      i++;
      continue;
    }

    // Horizontal rule (`---`, `***`, `___`)
    if (/^(?:-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
      blocks.push({ type: "hr" });
      i++;
      continue;
    }

    // Fenced code block
    if (trimmed.startsWith("```")) {
      const language = trimmed.slice(3).trim();
      const codeLines: string[] = [];
      i++;
      while (i < lines.length && !lines[i].trim().startsWith("```")) {
        codeLines.push(lines[i]);
        i++;
      }
      i++;
      blocks.push({ type: "code", language, code: codeLines.join("\n") });
      continue;
    }

    // Markdown Table
    if (trimmed.includes("|") && isTableSeparatorLine(lines[i + 1])) {
      const headers = splitTableRow(trimmed);
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && lines[i].trim().includes("|")) {
        const rowCells = splitTableRow(lines[i]);
        if (rowCells.some((c) => c.length > 0)) {
          rows.push(rowCells);
        }
        i++;
      }
      blocks.push({ type: "table", headers, rows });
      continue;
    }

    // Headers
    const headerMatch = trimmed.match(/^(#{1,6})\s+(.*)$/);
    if (headerMatch) {
      blocks.push({
        type: "header",
        level: headerMatch[1].length,
        text: headerMatch[2],
      });
      i++;
      continue;
    }

    // Blockquote / Callout
    if (trimmed.startsWith(">")) {
      const quoteLines: string[] = [];
      while (i < lines.length && lines[i].trim().startsWith(">")) {
        quoteLines.push(lines[i].trim().replace(/^>\s?/, ""));
        i++;
      }
      blocks.push({ type: "blockquote", text: quoteLines.join(" ") });
      continue;
    }

    // List item (preserving indentation for nested sub-bullets)
    const unorderedMatch = line.match(/^(\s*)[-*+]\s+(.*)$/);
    const orderedMatch = line.match(/^(\s*)\d+\.\s+(.*)$/);
    if (unorderedMatch || orderedMatch) {
      const items: ListEntry[] = [];
      const ordered = Boolean(orderedMatch);
      while (i < lines.length) {
        const cur = lines[i];
        const m = ordered
          ? cur.match(/^(\s*)\d+\.\s+(.*)$/)
          : cur.match(/^(\s*)[-*+]\s+(.*)$/);
        if (!m) break;
        items.push({ indent: m[1].length, text: m[2] });
        i++;
      }
      blocks.push({ type: "list", items, ordered });
      continue;
    }

    // Normal paragraph
    const pLines: string[] = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !/^(?:-{3,}|\*{3,}|_{3,})$/.test(lines[i].trim()) &&
      !lines[i].trim().startsWith("```") &&
      !lines[i].trim().match(/^#{1,6}\s+/) &&
      !(lines[i].trim().includes("|") && isTableSeparatorLine(lines[i + 1])) &&
      !/^\s*[-*+]\s+/.test(lines[i]) &&
      !/^\s*\d+\.\s+/.test(lines[i]) &&
      !lines[i].trim().startsWith(">")
    ) {
      pLines.push(lines[i].trim());
      i++;
    }
    if (pLines.length > 0) {
      blocks.push({ type: "paragraph", text: pLines.join(" ") });
    }
  }

  return blocks;
}

function BlockRenderer({ block }: { block: Block }) {
  if (block.type === "hr") {
    return <hr className="my-4 border-border/70" />;
  }

  if (block.type === "header") {
    const textContent = <InlineRenderer text={block.text} />;
    if (block.level <= 2) {
      return (
        <h2 className="text-base font-semibold tracking-tight text-foreground pt-1 border-b border-border/60 pb-1.5">
          {textContent}
        </h2>
      );
    }
    if (block.level === 3) {
      return (
        <h3 className="flex items-center gap-2 text-[14.5px] font-semibold tracking-tight text-foreground pt-0.5">
          <span className="h-3.5 w-1 rounded-full bg-primary shrink-0" aria-hidden="true" />
          <span>{textContent}</span>
        </h3>
      );
    }
    return (
      <h4 className="text-[13px] font-semibold text-foreground pt-1">
        {textContent}
      </h4>
    );
  }

  if (block.type === "code") {
    return <CodeBlock code={block.code} language={block.language} />;
  }

  if (block.type === "table") {
    return (
      <div
        tabIndex={0}
        role="region"
        aria-label="Structured engineering data"
        className="my-2.5 overflow-x-auto rounded-xl border border-border/80 bg-card shadow-xs focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary"
      >
        <table className="w-full border-collapse text-left text-xs">
          {block.headers.length > 0 && (
            <thead className="sticky top-0 z-10 border-b border-border bg-secondary/80 text-[11px] font-semibold uppercase tracking-wide text-foreground/85 backdrop-blur-sm">
              <tr>
                {block.headers.map((h, i) => (
                  <th key={i} scope="col" className="px-3.5 py-2.5 whitespace-nowrap">
                    <InlineRenderer text={h} />
                  </th>
                ))}
              </tr>
            </thead>
          )}
          <tbody className="divide-y divide-border/65">
            {block.rows.map((row, rIdx) => (
              <tr
                key={rIdx}
                className="transition-colors even:bg-muted/20 hover:bg-accent/40"
              >
                {block.headers.map((_, cIdx) => {
                  const cell = row[cIdx] ?? "";
                  return (
                    <td
                      key={cIdx}
                      className={cn(
                        "px-3.5 py-2.5 align-top leading-relaxed",
                        cIdx === 0 ? "font-medium text-foreground" : "text-foreground/85"
                      )}
                    >
                      <InlineRenderer text={cell} />
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  }

  if (block.type === "list") {
    const Tag = block.ordered ? "ol" : "ul";
    return (
      <Tag className={cn("space-y-1.5 my-1.5", block.ordered ? "list-decimal pl-5" : "pl-1")}>
        {block.items.map((item, i) => {
          const isNested = item.indent >= 2;
          if (block.ordered) {
            return (
              <li
                key={i}
                className={cn(
                  "text-foreground/90 leading-relaxed pl-0.5",
                  isNested && "ml-4 text-[13px] text-muted-foreground"
                )}
              >
                <InlineRenderer text={item.text} />
              </li>
            );
          }
          return (
            <li
              key={i}
              className={cn(
                "flex items-start gap-2.5 leading-relaxed",
                isNested ? "ml-5 text-[12.5px] text-muted-foreground" : "text-foreground/90"
              )}
            >
              <span
                aria-hidden="true"
                className={cn(
                  "mt-2 shrink-0 rounded-full",
                  isNested
                    ? "h-1 w-1 border border-muted-foreground/70"
                    : "h-1.5 w-1.5 bg-primary/70"
                )}
              />
              <span className="min-w-0 flex-1">
                <InlineRenderer text={item.text} />
              </span>
            </li>
          );
        })}
      </Tag>
    );
  }

  if (block.type === "blockquote") {
    return (
      <div className="my-2 flex items-start gap-2.5 rounded-r-xl border-l-[3px] border-primary bg-primary/[0.06] dark:bg-primary/[0.11] px-3.5 py-2.5 text-[13px] leading-relaxed text-foreground">
        <Sparkles className="mt-0.5 h-3.5 w-3.5 shrink-0 text-primary" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <InlineRenderer text={block.text} />
        </div>
      </div>
    );
  }

  return (
    <p className="text-foreground/90 leading-relaxed">
      <InlineRenderer text={block.text} />
    </p>
  );
}

function CodeBlock({ code, language }: { code: string; language: string }) {
  const [copied, setCopied] = useState(false);

  const copyToClipboard = () => {
    navigator.clipboard.writeText(code);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  return (
    <div className="relative my-3 rounded-xl border border-zinc-800 bg-zinc-950 text-zinc-100 overflow-hidden font-mono text-xs shadow-xs">
      <div className="flex items-center justify-between px-3.5 py-1.5 border-b border-zinc-800 bg-zinc-900/70 text-zinc-400">
        <span className="uppercase tracking-wider font-semibold text-[10px]">
          {language || "code"}
        </span>
        <button
          type="button"
          onClick={copyToClipboard}
          className="flex items-center gap-1 text-[11px] hover:text-zinc-200 transition-colors"
        >
          {copied ? (
            <>
              <Check className="h-3 w-3 text-emerald-400" />
              <span className="text-emerald-400">Copied</span>
            </>
          ) : (
            <>
              <Copy className="h-3 w-3" />
              <span>Copy</span>
            </>
          )}
        </button>
      </div>
      <pre className="p-3.5 overflow-x-auto leading-relaxed">
        <code>{code}</code>
      </pre>
    </div>
  );
}

const STATUS_BADGE_MAP: Record<
  string,
  { style: string; icon: "good" | "warn" | "unknown" | "high" | "merged" | "open" | "active" }
> = {
  "Good": {
    style:
      "border-[var(--theme-forest)]/25 bg-[var(--theme-forest-soft)] text-[var(--theme-forest)]",
    icon: "good",
  },
  "Needs attention": {
    style:
      "border-[var(--theme-amber)]/30 bg-[var(--theme-amber-soft)] text-[var(--theme-amber)]",
    icon: "warn",
  },
  "Unknown": {
    style:
      "border-border bg-secondary text-muted-foreground",
    icon: "unknown",
  },
  "High": {
    style:
      "border-[var(--theme-crimson)]/25 bg-[var(--theme-crimson-soft)] text-[var(--theme-crimson)]",
    icon: "high",
  },
  "Medium": {
    style:
      "border-[var(--theme-amber)]/25 bg-[var(--theme-amber-soft)] text-[var(--theme-amber)]",
    icon: "warn",
  },
  "Low": {
    style:
      "border-[var(--theme-cobalt)]/25 bg-[var(--theme-cobalt-soft)] text-[var(--theme-cobalt)]",
    icon: "unknown",
  },
  "MERGED": {
    style:
      "border-[var(--theme-indigo)]/25 bg-[var(--theme-indigo-soft)] text-[var(--theme-indigo)]",
    icon: "merged",
  },
  "OPEN": {
    style:
      "border-[var(--theme-forest)]/25 bg-[var(--theme-forest-soft)] text-[var(--theme-forest)]",
    icon: "open",
  },
  "CLOSED": {
    style:
      "border-[var(--theme-crimson)]/25 bg-[var(--theme-crimson-soft)] text-[var(--theme-crimson)]",
    icon: "unknown",
  },
  "Active": {
    style:
      "border-[var(--theme-forest)]/25 bg-[var(--theme-forest-soft)] text-[var(--theme-forest)]",
    icon: "active",
  },
  "Single contributor": {
    style:
      "border-[var(--theme-amber)]/30 bg-[var(--theme-amber-soft)] text-[var(--theme-amber)]",
    icon: "warn",
  },
};

function StatusBadgePill({ label }: { label: string }) {
  const cfg = STATUS_BADGE_MAP[label];
  if (!cfg) return <span>[{label}]</span>;

  const Icon =
    cfg.icon === "good" || cfg.icon === "active"
      ? CheckCircle2
      : cfg.icon === "warn"
      ? AlertTriangle
      : cfg.icon === "high"
      ? Flame
      : cfg.icon === "merged" || cfg.icon === "open"
      ? GitPullRequest
      : HelpCircle;

  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium align-middle whitespace-nowrap",
        cfg.style
      )}
    >
      <Icon className="h-3 w-3 shrink-0" aria-hidden="true" />
      <span>{label}</span>
    </span>
  );
}

function isSafeHref(url: string): boolean {
  const trimmed = url.trim();
  return (
    trimmed.startsWith("https://") ||
    trimmed.startsWith("http://") ||
    trimmed.startsWith("/")
  );
}

function InlineRenderer({ text }: { text: string }) {
  const tokens = tokenizeInline(text);

  return (
    <>
      {tokens.map((token, i) => {
        if (token.type === "bold") {
          return (
            <strong key={i} className="font-semibold text-foreground">
              <InlineRenderer text={token.text} />
            </strong>
          );
        }
        if (token.type === "italic") {
          return (
            <em key={i} className="italic text-muted-foreground">
              <InlineRenderer text={token.text} />
            </em>
          );
        }
        if (token.type === "link") {
          if (!isSafeHref(token.url)) {
            return <InlineRenderer key={i} text={token.text} />;
          }
          const isExternal = token.url.startsWith("http");
          return (
            <a
              key={i}
              href={token.url}
              target={isExternal ? "_blank" : undefined}
              rel={isExternal ? "noopener noreferrer" : undefined}
              className="inline-flex items-center gap-0.5 font-medium text-primary underline decoration-primary/35 underline-offset-2 hover:decoration-primary transition-colors"
            >
              <InlineRenderer text={token.text} />
              {isExternal && <ExternalLink className="h-2.5 w-2.5 opacity-75 shrink-0" aria-hidden="true" />}
            </a>
          );
        }
        if (token.type === "badge") {
          return <StatusBadgePill key={i} label={token.text} />;
        }
        if (token.type === "code") {
          const val = token.text.trim();
          const isIssue = /^[A-Z]+-\d+$/.test(val) || /^#\d+$/.test(val);
          const isRel = /^:[A-Z_]+$/.test(val);
          const isSha = /^[0-9a-f]{7,40}$/i.test(val);

          return (
            <code
              key={i}
              className={cn(
                "rounded-md px-1.5 py-0.5 font-mono text-[11.5px] font-medium border",
                isIssue
                  ? "border-[var(--theme-crimson)]/25 bg-[var(--theme-crimson-soft)] text-[var(--theme-crimson)]"
                  : isRel
                  ? "border-[var(--theme-cobalt)]/25 bg-[var(--theme-cobalt-soft)] text-[var(--theme-cobalt)]"
                  : isSha
                  ? "border-[var(--theme-indigo)]/25 bg-[var(--theme-indigo-soft)] text-[var(--theme-indigo)]"
                  : "border-border/80 bg-secondary/80 text-foreground"
              )}
            >
              {token.text}
            </code>
          );
        }
        return <span key={i}>{token.text}</span>;
      })}
    </>
  );
}

type InlineToken =
  | { type: "text" | "bold" | "italic" | "code" | "badge"; text: string }
  | { type: "link"; text: string; url: string };

function tokenizeInline(text: string): InlineToken[] {
  const tokens: InlineToken[] = [];
  const regex =
    /(\[[^\]]+\]\([^)]+\)|\[(Good|Needs attention|Unknown|High|Medium|Low|MERGED|OPEN|CLOSED|Active|Single contributor)\]|\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`)/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;

  while ((match = regex.exec(text)) !== null) {
    if (match.index > lastIndex) {
      tokens.push({
        type: "text",
        text: text.slice(lastIndex, match.index),
      });
    }

    const raw = match[0];
    if (raw.startsWith("[") && raw.includes("](") && raw.endsWith(")")) {
      const splitIdx = raw.indexOf("](");
      tokens.push({
        type: "link",
        text: raw.slice(1, splitIdx),
        url: raw.slice(splitIdx + 2, -1),
      });
    } else if (raw.startsWith("[") && raw.endsWith("]")) {
      tokens.push({ type: "badge", text: raw.slice(1, -1) });
    } else if (raw.startsWith("**") && raw.endsWith("**")) {
      tokens.push({ type: "bold", text: raw.slice(2, -2) });
    } else if (raw.startsWith("*") && raw.endsWith("*")) {
      tokens.push({ type: "italic", text: raw.slice(1, -1) });
    } else if (raw.startsWith("`") && raw.endsWith("`")) {
      tokens.push({ type: "code", text: raw.slice(1, -1) });
    }

    lastIndex = regex.lastIndex;
  }

  if (lastIndex < text.length) {
    tokens.push({ type: "text", text: text.slice(lastIndex) });
  }

  return tokens;
}
