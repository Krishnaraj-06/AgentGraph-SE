import api from "./api";

export interface JiraStatus {
  connected: boolean;
  account?: string;
  site_url?: string;
  public_mode?: boolean;
}

export interface JiraIssueItem {
  id: string;
  issue_key: string;
  summary: string;
  description?: string | null;
  status: string;
  priority?: string | null;
  issue_type?: string | null;
  assignee?: string | null;
  reporter?: string | null;
  sprint_name?: string | null;
  epic_key?: string | null;
  epic_summary?: string | null;
  story_points?: number | null;
  is_closed: boolean;
  url?: string | null;
}

export interface CreateManualJiraIssueInput {
  issue_key: string;
  summary: string;
  description?: string;
  status?: string;
  priority?: string;
  issue_type?: string;
  assignee?: string;
  sprint_name?: string;
  epic_key?: string;
  story_points?: number;
}

export const jiraApi = {
  status: async (workspaceSlug: string): Promise<JiraStatus> => {
    const { data } = await api.get<JiraStatus>(
      `/api/v1/workspaces/${workspaceSlug}/jira/status`
    );
    return data;
  },

  connect: async (
    workspaceSlug: string,
    credentials: {
      site_url: string;
      email?: string;
      api_token?: string;
      public_mode?: boolean;
    }
  ): Promise<JiraStatus> => {
    const { data } = await api.post<JiraStatus>(
      `/api/v1/workspaces/${workspaceSlug}/jira/connect`,
      credentials
    );
    return data;
  },

  linkProject: async (
    workspaceSlug: string,
    projectId: string,
    jiraProjectKey: string,
    siteUrl?: string
  ): Promise<{
    project_id: string;
    jira_project_key: string;
    site_url?: string;
    public_mode?: boolean;
  }> => {
    const { data } = await api.post(
      `/api/v1/workspaces/${workspaceSlug}/jira/link-project`,
      {
        project_id: projectId,
        jira_project_key: jiraProjectKey,
        ...(siteUrl ? { site_url: siteUrl } : {}),
      }
    );
    return data;
  },

  syncProject: async (
    workspaceSlug: string,
    projectId: string,
    siteUrl?: string
  ): Promise<{
    project_id: string;
    issues_ingested: number;
    site_url?: string;
    public_mode?: boolean;
  }> => {
    const { data } = await api.post(
      `/api/v1/workspaces/${workspaceSlug}/jira/sync/${projectId}`,
      undefined,
      {
        timeout: 180_000,
        params: siteUrl ? { site_url: siteUrl } : undefined,
      }
    );
    return data;
  },

  listProjectIssues: async (
    workspaceSlug: string,
    projectId: string
  ): Promise<JiraIssueItem[]> => {
    const { data } = await api.get<JiraIssueItem[]>(
      `/api/v1/workspaces/${workspaceSlug}/jira/projects/${projectId}/issues`
    );
    return data;
  },

  createManualIssue: async (
    workspaceSlug: string,
    projectId: string,
    payload: CreateManualJiraIssueInput
  ): Promise<JiraIssueItem> => {
    const { data } = await api.post<JiraIssueItem>(
      `/api/v1/workspaces/${workspaceSlug}/jira/projects/${projectId}/manual-issue`,
      payload
    );
    return data;
  },

  deleteManualIssue: async (
    workspaceSlug: string,
    projectId: string,
    issueId: string
  ): Promise<void> => {
    await api.delete(
      `/api/v1/workspaces/${workspaceSlug}/jira/projects/${projectId}/issues/${issueId}`
    );
  },
};
