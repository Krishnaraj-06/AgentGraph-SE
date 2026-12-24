"use client";

import React, { useState } from "react";
import { Check, Copy } from "lucide-react";
import { cn } from "@/lib/utils";

interface MarkdownContentProps {
  content: string;
  className?: string;
  workspaceSlug?: string;
  projectId?: string;
}

export function MarkdownContent({ content, className }: MarkdownContentProps) {
  // Parse blocks: code blocks, tables, lists, headers, paragraphs
  const blocks = parseMarkdownBlocks(content);

  return (
    <div className={cn("space-y-3 text-sm leading-relaxed", className)}>
      {blocks.map((block, idx) => (
        <BlockRenderer key={idx} block={block} />
      ))}
    </div>
  );
}

type Block =
  | { type: "header"; level: number; text: string }
  | { type: "code"; language: string; code: string }
  | { type: "list"; items: string[]; ordered: boolean }
  | { type: "table"; headers: string[]; rows: string[][] }
  | { type: "blockquote"; text: string }
  | { type: "paragraph"; text: string };

function parseMarkdownBlocks(markdown: string): Block[] {
  const lines = markdown.split("\n");
  const blocks: Block[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];

    // Fenced code block
    if (line.trim().startsWith("```")) {
      const language = line.trim().slice(3).trim();
      const codeLines: string[] = [];
      i++;
      while (i < lines.length && !lines[i].trim().startsWith("```")) {
        codeLines.push(lines[i]);
        i++;
      }
      i++; // skip closing ```
      blocks.push({ type: "code", language, code: codeLines.join("\n") });
      continue;
    }

    // Markdown Table
    if (line.includes("|") && lines[i + 1] && lines[i + 1].includes("---")) {
      const headers = line
        .split("|")
        .map((c) => c.trim())
        .filter((c) => c.length > 0);
      i += 2; // skip header line and separator line
      const rows: string[][] = [];
      while (i < lines.length && lines[i].includes("|")) {
        const rowCells = lines[i]
          .split("|")
          .map((c) => c.trim())
          .filter((c, idx, arr) => idx > 0 && idx < arr.length - 1 || c.length > 0);
        if (rowCells.length > 0) {
          rows.push(rowCells);
        }
        i++;
      }
      blocks.push({ type: "table", headers, rows });
      continue;
    }

    // Empty line
    if (!line.trim()) {
      i++;
      continue;
    }

    // Headers
    const headerMatch = line.match(/^(#{1,6})\s+(.*)$/);
    if (headerMatch) {
      blocks.push({
        type: "header",
        level: headerMatch[1].length,
        text: headerMatch[2],
      });
      i++;
      continue;
    }

    // Blockquote
    if (line.trim().startsWith(">")) {
      const quoteLines: string[] = [];
      while (i < lines.length && lines[i].trim().startsWith(">")) {
        quoteLines.push(lines[i].replace(/^>\s?/, ""));
        i++;
      }
      blocks.push({ type: "blockquote", text: quoteLines.join("\n") });
      continue;
    }

    // List item (ordered or unordered)
    const isUnordered = /^[-*+]\s+/.test(line.trim());
    const isOrdered = /^\d+\.\s+/.test(line.trim());
    if (isUnordered || isOrdered) {
      const items: string[] = [];
      const ordered = isOrdered;
      while (
        i < lines.length &&
        ((ordered && /^\d+\.\s+/.test(lines[i].trim())) ||
          (!ordered && /^[-*+]\s+/.test(lines[i].trim())))
      ) {
        items.push(
          lines[i]
            .trim()
            .replace(/^[-*+]\s+/, "")
            .replace(/^\d+\.\s+/, "")
        );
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
      !lines[i].trim().startsWith("```") &&
      !lines[i].match(/^#{1,6}\s+/) &&
      !/^[-*+]\s+/.test(lines[i].trim()) &&
      !/^\d+\.\s+/.test(lines[i].trim()) &&
      !lines[i].trim().startsWith(">")
    ) {
      pLines.push(lines[i]);
      i++;
    }
    if (pLines.length > 0) {
      blocks.push({ type: "paragraph", text: pLines.join("\n") });
    }
  }

  return blocks;
}

function BlockRenderer({ block }: { block: Block }) {
  if (block.type === "header") {
    const textContent = <InlineRenderer text={block.text} />;
    if (block.level === 1) {
      return (
        <h1 className="text-lg font-bold tracking-tight text-foreground border-b pb-1.5 mt-3 mb-2">
          {textContent}
        </h1>
      );
    }
    if (block.level === 2) {
      return (
        <h2 className="text-base font-semibold text-foreground tracking-tight mt-2 mb-1.5">
          {textContent}
        </h2>
      );
    }
    if (block.level === 3) {
      return (
        <h3 className="text-sm font-semibold text-foreground mt-2 mb-1">
          {textContent}
        </h3>
      );
    }
    return (
      <h4 className="text-sm font-medium text-foreground mt-1.5 mb-1">
        {textContent}
      </h4>
    );
  }

  if (block.type === "code") {
    return <CodeBlock code={block.code} language={block.language} />;
  }

  if (block.type === "table") {
    return (
      <div className="overflow-x-auto my-3 rounded-lg border bg-card">
        <table className="w-full text-left text-xs">
          {block.headers.length > 0 && (
            <thead className="border-b bg-muted/60 font-semibold text-foreground">
              <tr>
                {block.headers.map((h, i) => (
                  <th key={i} className="px-3 py-2">
                    <InlineRenderer text={h} />
                  </th>
                ))}
              </tr>
            </thead>
          )}
          <tbody className="divide-y divide-border">
            {block.rows.map((row, rIdx) => (
              <tr key={rIdx} className="hover:bg-muted/30 transition-colors">
                {row.map((cell, cIdx) => (
                  <td key={cIdx} className="px-3 py-2 text-muted-foreground">
                    <InlineRenderer text={cell} />
                  </td>
                ))}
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
      <Tag
        className={cn(
          "space-y-1.5 my-2 pl-5",
          block.ordered ? "list-decimal" : "list-disc"
        )}
      >
        {block.items.map((item, i) => (
          <li key={i} className="text-muted-foreground leading-relaxed pl-0.5">
            <InlineRenderer text={item} />
          </li>
        ))}
      </Tag>
    );
  }

  if (block.type === "blockquote") {
    return (
      <div className="border-l-2 border-primary/50 pl-3.5 my-2 italic text-muted-foreground bg-primary/5 py-1.5 rounded-r">
        <InlineRenderer text={block.text} />
      </div>
    );
  }

  return (
    <p className="text-muted-foreground leading-relaxed">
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
    <div className="relative my-3 rounded-lg border bg-zinc-950 text-zinc-100 overflow-hidden font-mono text-xs">
      <div className="flex items-center justify-between px-3 py-1.5 border-b border-zinc-800 bg-zinc-900/60 text-zinc-400">
        <span className="uppercase tracking-wider font-semibold text-[10px]">
          {language || "code"}
        </span>
        <button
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
      <pre className="p-3 overflow-x-auto leading-relaxed">
        <code>{code}</code>
      </pre>
    </div>
  );
}

/**
 * Renders inline formatting: bold, italic, inline code, and entity highlights
 */
function InlineRenderer({ text }: { text: string }) {
  // Tokenize string for **bold**, *italic*, `code`
  const tokens = tokenizeInline(text);

  return (
    <>
      {tokens.map((token, i) => {
        if (token.type === "bold") {
          return (
            <strong key={i} className="font-semibold text-foreground">
              {token.text}
            </strong>
          );
        }
        if (token.type === "italic") {
          return (
            <em key={i} className="italic">
              {token.text}
            </em>
          );
        }
        if (token.type === "code") {
          // Highlight entity badges like PR numbers, commit shas, issue keys
          const isIssue = /^[A-Z]+-\d+$/.test(token.text.trim());
          const isPR = /^#\d+$/.test(token.text.trim());
          const isRel = /^:[A-Z_]+$/.test(token.text.trim());

          return (
            <code
              key={i}
              className={cn(
                "rounded px-1.5 py-0.5 font-mono text-xs font-medium",
                isIssue
                  ? "bg-[#b8432f]/10 text-[#b8432f] dark:text-[#fca5a5] border border-[#b8432f]/20"
                  : isPR
                  ? "bg-[#166534]/10 text-[#166534] dark:text-[#6ee7b7] border border-[#166534]/20"
                  : isRel
                  ? "bg-[#1a48ba]/10 text-[#1a48ba] dark:text-[#93b4fc] border border-[#1a48ba]/20"
                  : "bg-muted text-foreground border border-border"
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

interface InlineToken {
  type: "text" | "bold" | "italic" | "code";
  text: string;
}

function tokenizeInline(text: string): InlineToken[] {
  const tokens: InlineToken[] = [];
  const regex = /(\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`)/g;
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
    if (raw.startsWith("**") && raw.endsWith("**")) {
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
