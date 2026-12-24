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
    | "project";
  id: string;
  title: string;
  detail?: string | null;
}

export interface CopilotChatRequest {
  message: string;
  project_id?: string | null;
  conversation_history?: ChatMessage[];
  include_graph_context?: boolean;
}

export interface CopilotChatResponse {
  answer: string;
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
};

