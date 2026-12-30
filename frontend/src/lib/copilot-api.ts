import api from "@/lib/api";

export interface ChatMessage {
  role: "user" | "assistant" | "system";
  content: string;
}

export interface CopilotEvidence {
  type:
    | "commit"
    | "pull_request"
    | "issue"
    | "graph_node"
    | "graph_relationship"
    | "file"
    | "developer"
    | "project"
    | "theme"
    | "health_check"
    | "next_step";
  id: string;
  title: string;
  detail?: string | null;
}

export interface CopilotKeyFact {
  label: string;
  value: string;
  tone: "default" | "positive" | "warning" | "danger" | "info";
}

export interface CopilotProofCard {
  type:
    | "commit"
    | "pull_request"
    | "issue"
    | "file"
    | "developer"
    | "theme"
    | "health_check"
    | "next_step"
    | "graph_node"
    | "project";
  id: string;
  title: string;
  subtitle?: string | null;
  excerpt?: string | null;
  status?: string | null;
  url?: string | null;
  files: string[];
  meta: Record<string, unknown>;
}

export interface CopilotChatRequest {
  message: string;
  project_id?: string | null;
  conversation_history?: ChatMessage[];
  include_graph_context?: boolean;
}

export interface CopilotPendingAction {
  action_type: "push_commit";
  title: string;
  description?: string | null;
  project_id: string;
  project_name: string;
  repo_full_name: string;
  branch: string;
  base_branch?: string | null;
  create_branch: boolean;
  open_pr: boolean;
  pr_title?: string | null;
  file_path: string;
  commit_message: string;
  content: string;
  existing_sha?: string | null;
  diff_preview?: string | null;
  requires_pat_warning?: string | null;
}

export interface CopilotExecuteActionRequest {
  action_type: "push_commit";
  project_id: string;
  branch: string;
  base_branch?: string | null;
  create_branch: boolean;
  open_pr: boolean;
  pr_title?: string | null;
  file_path: string;
  commit_message: string;
  content: string;
  existing_sha?: string | null;
}

export interface CopilotExecuteActionResponse {
  success: boolean;
  message: string;
  project_id: string;
  repo_full_name: string;
  branch: string;
  commit_sha?: string | null;
  commit_url?: string | null;
  file_path?: string | null;
  file_url?: string | null;
  pr_number?: number | null;
  pr_url?: string | null;
}

export interface CopilotChatResponse {
  answer: string;
  verdict_badge?: string | null;
  verdict_tone: "positive" | "warning" | "danger" | "info" | "neutral";
  verdict_title?: string | null;
  verbal_answer?: string | null;
  key_facts: CopilotKeyFact[];
  proofs: CopilotProofCard[];
  pending_action?: CopilotPendingAction | null;
  project_id?: string | null;
  project_name?: string | null;
  graph_available: boolean;
  graph_nodes_count: number;
  graph_relationships_count: number;
  evidence: CopilotEvidence[];
  suggested_followups: string[];
}

export interface CopilotProjectContext {
  project_id: string;
  project_name: string;
  github_repo: string | null;
  jira_project_key: string | null;
  synced_at: string | null;
  graph_available: boolean;
  graph_nodes_count: number;
  graph_relationships_count: number;
  total_commits: number;
  total_pull_requests: number;
  total_issues: number;
  top_contributors: string[];
  sample_prompts: string[];
}

export const copilotApi = {
  chat: async (
    workspaceSlug: string,
    request: CopilotChatRequest
  ): Promise<CopilotChatResponse> => {
    const res = await api.post<CopilotChatResponse>(
      `/api/v1/workspaces/${workspaceSlug}/copilot/chat`,
      request,
      { timeout: 60_000 }
    );
    return res.data;
  },

  getContext: async (
    workspaceSlug: string
  ): Promise<CopilotProjectContext[]> => {
    const res = await api.get<CopilotProjectContext[]>(
      `/api/v1/workspaces/${workspaceSlug}/copilot/context`
    );
    return res.data;
  },

  executeAction: async (
    workspaceSlug: string,
    payload: CopilotExecuteActionRequest
  ): Promise<CopilotExecuteActionResponse> => {
    const res = await api.post<CopilotExecuteActionResponse>(
      `/api/v1/workspaces/${workspaceSlug}/copilot/execute-action`,
      payload,
      { timeout: 60_000 }
    );
    return res.data;
  },
};

