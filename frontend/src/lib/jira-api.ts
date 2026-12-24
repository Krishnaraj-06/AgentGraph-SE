import api from "./api";

export interface JiraStatus {
  connected: boolean;
  account?: string;
  site_url?: string;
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
    credentials: { site_url: string; email: string; api_token: string }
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
    jiraProjectKey: string
  ): Promise<void> => {
    await api.post(`/api/v1/workspaces/${workspaceSlug}/jira/link-project`, {
      project_id: projectId,
      jira_project_key: jiraProjectKey,
    });
  },

  syncProject: async (
    workspaceSlug: string,
    projectId: string
  ): Promise<{ project_id: string; issues_ingested: number }> => {
    const { data } = await api.post(
      `/api/v1/workspaces/${workspaceSlug}/jira/sync/${projectId}`,
      undefined,
      { timeout: 180_000 }
    );
    return data;
  },
};
