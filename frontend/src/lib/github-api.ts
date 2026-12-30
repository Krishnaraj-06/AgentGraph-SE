import api from "@/lib/api";

export interface GitHubRepo {
  full_name: string;
  name: string;
  description: string | null;
  private: boolean;
  default_branch: string;
  stars: number;
  updated_at: string | null;
}

export interface GitHubConnectResponse {
  integration_id: string;
  github_username: string;
  repos: GitHubRepo[];
}

export interface SyncStatus {
  project_id: string;
  repo_full_name: string | null;
  synced_at: string | null;
  commit_count: number;
  pr_count: number;
  issue_count: number;
}

export interface PublicPresetRepo {
  name: string;
  full_name: string;
  stack: string;
  description: string;
  jira_site_url?: string | null;
  jira_project_key?: string | null;
}

export interface SyncResult {
  project_id: string;
  commits_ingested: number;
  prs_ingested: number;
  issues_ingested: number;
  skipped_commits: number;
  synced_at: string;
  sync_mode?: string;
}

export interface SyncJobStatus {
  job_id: string;
  project_id: string;
  status: string;
  progress: number;
  stage: string;
  message: string;
  error: string | null;
  summary: {
    commits?: number;
    pull_requests?: number;
    issues?: number;
    jira_issues_ingested?: number;
    jira_warning?: string;
    skipped_commits?: number;
    graph_stats?: Record<string, number>;
  } | null;
  sync_mode: string;
  auto_build_graph: boolean;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export const githubApi = {
  publicPresets: async (workspaceSlug: string): Promise<PublicPresetRepo[]> => {
    const res = await api.get(`/api/v1/workspaces/${workspaceSlug}/github/public-presets`);
    return res.data;
  },
  connect: async (workspaceSlug: string, token: string): Promise<GitHubConnectResponse> => {
    const res = await api.post(`/api/v1/workspaces/${workspaceSlug}/github/connect`, { token });
    return res.data;
  },

  status: async (workspaceSlug: string): Promise<{ connected: boolean; github_username?: string }> => {
    const res = await api.get(`/api/v1/workspaces/${workspaceSlug}/github/status`);
    return res.data;
  },

  linkRepo: async (workspaceSlug: string, projectId: string, repoFullName: string) => {
    const res = await api.post(`/api/v1/workspaces/${workspaceSlug}/github/link-repo`, {
      project_id: projectId,
      repo_full_name: repoFullName,
    });
    return res.data;
  },

  triggerSync: async (workspaceSlug: string, projectId: string): Promise<SyncResult> => {
    const res = await api.post(
      `/api/v1/workspaces/${workspaceSlug}/github/sync/${projectId}`,
      undefined,
      { timeout: 300_000 }
    );
    return res.data;
  },

  startSync: async (
    workspaceSlug: string,
    projectId: string,
    autoBuildGraph = true
  ): Promise<SyncJobStatus> => {
    const res = await api.post(
      `/api/v1/workspaces/${workspaceSlug}/github/sync/${projectId}/start`,
      undefined,
      { params: { auto_build_graph: autoBuildGraph } }
    );
    return res.data;
  },

  syncJobStatus: async (workspaceSlug: string, jobId: string): Promise<SyncJobStatus> => {
    const res = await api.get(`/api/v1/workspaces/${workspaceSlug}/github/sync/job/${jobId}`);
    return res.data;
  },

  latestSyncJobStatus: async (
    workspaceSlug: string,
    projectId: string
  ): Promise<SyncJobStatus | null> => {
    const res = await api.get(
      `/api/v1/workspaces/${workspaceSlug}/github/sync/project/${projectId}/status`
    );
    return res.data;
  },

  syncStatus: async (workspaceSlug: string, projectId: string): Promise<SyncStatus> => {
    const res = await api.get(`/api/v1/workspaces/${workspaceSlug}/github/sync-status/${projectId}`);
    return res.data;
  },
};
