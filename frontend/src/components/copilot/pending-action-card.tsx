"use client";

import { useId, useState } from "react";
import { CheckCircle2, ExternalLink, GitBranch, GitCommit, GitPullRequest, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Alert } from "@/components/ui/alert";
import type {
  CopilotExecuteActionRequest,
  CopilotExecuteActionResponse,
  CopilotPendingAction,
} from "@/lib/copilot-api";

interface PendingActionCardProps {
  action: CopilotPendingAction;
  status: "pending" | "executed" | "dismissed";
  result?: CopilotExecuteActionResponse | null;
  onExecute: (payload: CopilotExecuteActionRequest) => Promise<void>;
  onDismiss: () => void;
}

export function PendingActionCard({
  action,
  status,
  result,
  onExecute,
  onDismiss,
}: PendingActionCardProps) {
  const uid = useId();
  const [filePath, setFilePath] = useState(action.file_path);
  const [branch, setBranch] = useState(action.branch);
  const [commitMessage, setCommitMessage] = useState(action.commit_message);
  const [content, setContent] = useState(action.content);
  const [openPr, setOpenPr] = useState(action.open_pr);
  const [pushing, setPushing] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  if (status === "dismissed") return null;

  if (status === "executed" && result) {
    return (
      <div
        role="status"
        aria-live="polite"
        className="rounded-xl border border-[#166534]/35 bg-[#166534]/8 p-3.5 space-y-2"
      >
        <div className="flex items-center gap-2 text-xs font-semibold text-[#166534]">
          <CheckCircle2 className="h-4 w-4 shrink-0" />
          <span>{result.message}</span>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          {result.commit_url && (
            <a
              href={result.commit_url}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1 rounded-lg border border-border bg-card px-2.5 py-1 font-mono text-[11px] font-medium text-foreground hover:border-primary/50"
            >
              <GitCommit className="h-3 w-3 text-primary" />
              <span>View Commit {result.commit_sha?.slice(0, 7)}</span>
              <ExternalLink className="h-3 w-3 text-muted-foreground" />
            </a>
          )}
          {result.pr_url && result.pr_number && (
            <a
              href={result.pr_url}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1 rounded-lg border border-border bg-card px-2.5 py-1 text-[11px] font-medium text-foreground hover:border-primary/50"
            >
              <GitPullRequest className="h-3 w-3 text-[#166534]" />
              <span>PR #{result.pr_number}</span>
              <ExternalLink className="h-3 w-3 text-muted-foreground" />
            </a>
          )}
        </div>
      </div>
    );
  }

  const baseBranch = action.base_branch || "main";
  const willCreateBranch = branch.trim() !== baseBranch && (action.create_branch || openPr);

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!filePath.trim() || !commitMessage.trim() || !branch.trim()) return;
    setPushing(true);
    setErr(null);
    try {
      await onExecute({
        action_type: "push_commit",
        project_id: action.project_id,
        branch: branch.trim(),
        base_branch: baseBranch,
        create_branch: willCreateBranch,
        open_pr: openPr && branch.trim() !== baseBranch,
        pr_title: commitMessage.trim().split("\n")[0].slice(0, 120),
        file_path: filePath.trim(),
        commit_message: commitMessage.trim(),
        content,
        existing_sha: action.existing_sha ?? null,
      });
    } catch (error: unknown) {
      const detail = (error as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      setErr(typeof detail === "string" ? detail : "Could not push commit to GitHub.");
    } finally {
      setPushing(false);
    }
  };

  return (
    <form
      onSubmit={(e) => void handleSubmit(e)}
      className="rounded-xl border border-primary/30 bg-secondary/25 p-3.5 space-y-3"
      aria-label="Review and approve GitHub commit push"
    >
      <div className="flex items-start justify-between gap-2">
        <div>
          <div className="flex items-center gap-1.5 text-xs font-semibold text-foreground">
            <GitCommit className="h-3.5 w-3.5 text-primary" />
            <span>{action.title}</span>
          </div>
          <p className="text-[11px] text-muted-foreground mt-0.5">
            {action.description || `Review & approve commit on ${action.repo_full_name}`}
          </p>
        </div>
        <button
          type="button"
          onClick={onDismiss}
          aria-label="Cancel commit draft"
          className="rounded-md p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </div>

      {err && (
        <div role="alert">
          <Alert variant="error" className="py-2 text-xs">
            {err}
          </Alert>
        </div>
      )}

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
        <div className="space-y-1">
          <label htmlFor={`${uid}-path`} className="text-[11px] font-medium text-foreground">
            File Path
          </label>
          <Input
            id={`${uid}-path`}
            required
            autoCorrect="off"
            autoCapitalize="none"
            spellCheck={false}
            value={filePath}
            onChange={(e) => setFilePath(e.target.value)}
            className="h-8 font-mono text-xs"
          />
        </div>
        <div className="space-y-1">
          <label htmlFor={`${uid}-branch`} className="text-[11px] font-medium text-foreground flex items-center gap-1">
            <GitBranch className="h-3 w-3 text-muted-foreground" />
            <span>Target Branch</span>
          </label>
          <Input
            id={`${uid}-branch`}
            required
            autoCorrect="off"
            autoCapitalize="none"
            spellCheck={false}
            value={branch}
            onChange={(e) => setBranch(e.target.value)}
            className="h-8 font-mono text-xs"
          />
        </div>
      </div>

      <div className="space-y-1">
        <label htmlFor={`${uid}-msg`} className="text-[11px] font-medium text-foreground">
          Commit Message
        </label>
        <Input
          id={`${uid}-msg`}
          required
          value={commitMessage}
          onChange={(e) => setCommitMessage(e.target.value)}
          className="h-8 text-xs"
        />
      </div>

      <div className="space-y-1">
        <label htmlFor={`${uid}-content`} className="text-[11px] font-medium text-foreground">
          File Content
        </label>
        <textarea
          id={`${uid}-content`}
          rows={5}
          value={content}
          onChange={(e) => setContent(e.target.value)}
          className="w-full rounded-lg border border-input bg-card p-2.5 font-mono text-[11.5px] leading-relaxed text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        />
      </div>

      {action.diff_preview && (
        <details className="rounded-lg border border-border/70 bg-background/80 px-2.5 py-1.5 text-[11px]">
          <summary className="cursor-pointer font-medium text-muted-foreground hover:text-foreground">
            Preview unified diff
          </summary>
          <pre className="mt-1.5 max-h-36 overflow-auto whitespace-pre-wrap font-mono text-[11px] text-foreground/90">
            {action.diff_preview}
          </pre>
        </details>
      )}

      <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
        <label className="inline-flex items-center gap-1.5 text-[11px] text-muted-foreground cursor-pointer">
          <input
            type="checkbox"
            checked={openPr}
            onChange={(e) => {
              const checked = e.target.checked;
              setOpenPr(checked);
              if (checked && branch.trim() === baseBranch) {
                const slug = filePath.split("/").pop()?.toLowerCase().replace(/[^a-z0-9]+/g, "-") || "update";
                setBranch(`copilot/${slug}`);
              }
            }}
            className="rounded border-border accent-primary"
          />
          <span>Push on branch &amp; open Pull Request</span>
        </label>

        <div className="flex items-center gap-2">
          <Button type="button" size="sm" variant="ghost" onClick={onDismiss} disabled={pushing}>
            Cancel
          </Button>
          <Button type="submit" size="sm" loading={pushing} className="gap-1.5">
            <GitCommit className="h-3.5 w-3.5" />
            <span>Approve &amp; Push Commit</span>
          </Button>
        </div>
      </div>
    </form>
  );
}
