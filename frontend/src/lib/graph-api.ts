import api from "./api";

export interface GraphBuildResponse {
  job_id: string;
  project_id: string;
  status: string;
  progress: number;
  stage: string;
  message: string;
}

export interface GraphBuildStatus extends GraphBuildResponse {
  error: string | null;
  stats: {
    projects: number;
    developers: number;
    commits: number;
    files: number;
    branches: number;
    pull_requests: number;
    issues: number;
    relationships: number;
  } | null;
}

export interface GraphNode {
  id: string;
  label: string;
  title: string;
}

export interface GraphRelationship {
  source: string;
  type: string;
  target: string;
}

export interface ProjectGraph {
  project_id: string;
  nodes: GraphNode[];
  relationships: GraphRelationship[];
}

export interface CommitTimelineBucket {
  period_start: string;
  label: string;
  full_label: string;
  year: number;
  commits: number;
}

export interface OverviewContributor {
  id: string;
  name: string;
  github_login: string | null;
  aliases: string[];
  merged: boolean;
  last_active_at: string;
  active_last_30d: boolean;
}

export interface UncertainIdentityMatch {
  source_key: string;
  target_key: string;
  primary_name: string;
  primary_login: string | null;
  secondary_name: string;
  secondary_login: string | null;
  reason: string;
}

export interface ProjectInsightsOverview {
  project_id: string;
  project_name: string;
  github_repo: string | null;
  jira_project_key: string | null;
  synced_at: string | null;
  summary: string;
  recent_commits_30d: number;
  previous_commits_30d: number;
  days_since_last_activity: number | null;
  total_commits: number;
  commit_granularity: "week" | "month";
  commits_per_period: CommitTimelineBucket[];
  open_prs: number;
  merged_prs: number;
  closed_prs: number;
  active_contributors_30d: OverviewContributor[];
  all_contributors: OverviewContributor[];
  all_time_contributors_count: number;
  uncertain_identity_matches: UncertainIdentityMatch[];
  last_activity_at: string | null;
  total_issues: number;
  data_notes: string[];
}

export interface TimelinePersonRef {
  id: string;
  name: string;
  github_login: string | null;
}

export interface TimelinePrRef {
  number: number;
  title: string;
  state: string;
  url: string | null;
}

export interface TimelineIssueRef {
  issue_key: string;
  summary: string;
  status: string;
  is_closed: boolean;
  url: string | null;
}

export interface TimelineCommitItem {
  sha: string;
  short_sha: string;
  message: string;
  first_line: string;
  committed_at: string;
  author_id: string;
  author_name: string;
  author_login: string | null;
  changed_files: string[];
  changed_files_total: number;
  files_fetched: boolean;
  github_url: string | null;
  evidence_reasons: string[];
  linked_pr_numbers?: number[];
  linked_issue_keys?: string[];
}

export interface TimelineThemeCard {
  theme_id: string;
  label: string;
  summary: string;
  status_note: string;
  date_start: string;
  date_end: string;
  commit_count: number;
  people: TimelinePersonRef[];
  related_prs: TimelinePrRef[];
  related_issues: TimelineIssueRef[];
  commits: TimelineCommitItem[];
}

export interface TimelinePeriodItem {
  kind: "period";
  id: string;
  label: string;
  granularity: "week" | "month";
  start_date: string;
  end_date: string;
  commit_count: number;
  themes: TimelineThemeCard[];
}

export interface TimelineGapItem {
  kind: "gap";
  id: string;
  days: number;
  label: string;
  start_date: string;
  end_date: string;
}

export type TimelineItem = TimelinePeriodItem | TimelineGapItem;

export interface TimelineThemeSummary {
  id: string;
  label: string;
  commit_count: number;
}

export interface ProjectTimelineResponse {
  project_id: string;
  project_name: string;
  github_repo: string | null;
  total_commits: number;
  missing_files_count: number;
  other_commits_count: number;
  ai_labels_used: boolean;
  ai_model: string | null;
  themes_summary: TimelineThemeSummary[];
  filters: {
    themes: TimelineThemeSummary[];
    people: TimelinePersonRef[];
  };
  items: TimelineItem[];
}

export interface BackfillFilesResponse {
  commits_updated: number;
  prs_updated: number;
  remaining_missing_commits: number;
  rate_limit_remaining: number | null;
  rate_limit_reset: number | null;
  stopped_for_rate_limit: boolean;
}

export interface PeopleThemeTag {
  theme_id: string;
  label: string;
}

export interface PeoplePrItem {
  number: number;
  title: string;
  state: string;
  url: string | null;
  created_at: string;
  merged_at: string | null;
}

export interface PeopleIssueItem {
  issue_key: string;
  summary: string;
  status: string;
  is_closed: boolean;
  url: string | null;
  role: string;
}

export interface PeopleCommitItem {
  sha: string;
  short_sha: string;
  first_line: string;
  committed_at: string;
  github_url: string | null;
  theme_id: string;
  theme_label: string;
  changed_files: string[];
  changed_files_total: number;
  files_fetched: boolean;
}

export interface PersonProfile {
  id: string;
  name: string;
  github_login: string | null;
  github_url: string | null;
  aliases: string[];
  merged: boolean;
  last_active_at: string;
  active_last_30d: boolean;
  recent_work_summary: string;
  themes: PeopleThemeTag[];
  prs: PeoplePrItem[];
  issues: PeopleIssueItem[];
  recent_commits: PeopleCommitItem[];
  has_older_commits?: boolean;
  recent_commits_limit?: number;
}

export interface WhoKnowsWhatPerson {
  id: string;
  name: string;
  github_login: string | null;
  github_url: string | null;
  last_active_at: string;
}

export interface WhoKnowsWhatItem {
  theme_id: string;
  label: string;
  people: WhoKnowsWhatPerson[];
  single_contributor: boolean;
}

export interface ResolvedIdentityMatch {
  source_key: string;
  target_key: string;
  primary_name: string;
  secondary_name: string;
  status: "confirmed" | "dismissed";
}

export interface ProjectPeopleResponse {
  project_id: string;
  project_name: string;
  github_repo: string | null;
  active_people: PersonProfile[];
  earlier_people: PersonProfile[];
  who_knows_what: WhoKnowsWhatItem[];
  uncertain_identity_matches: UncertainIdentityMatch[];
  resolved_identity_matches: ResolvedIdentityMatch[];
}

export interface HealthEvidenceItem {
  label: string;
  detail: string;
  date: string | null;
  url: string | null;
}

export interface HealthCheckCard {
  id: string;
  title: string;
  status: "good" | "needs_attention" | "unknown";
  status_label: string;
  why_it_matters: string;
  metric_summary: string;
  evidence: HealthEvidenceItem[];
  suggested_fix: string;
}

export interface ProjectHealthResponse {
  project_id: string;
  project_name: string;
  github_repo: string | null;
  default_branch: string | null;
  summary: string;
  counts: {
    needs_attention: number;
    unknown: number;
    good: number;
  };
  missing_notes: string[];
  cards: HealthCheckCard[];
}

export interface NextStepEvidenceLink {
  label: string;
  view: "overview" | "timeline" | "people" | "health" | "graph" | null;
  url: string | null;
}

export interface NextStepSuggestion {
  id: string;
  action: string;
  why_it_matters: string;
  priority: "High" | "Medium" | "Low";
  priority_reason: string;
  effort: "Small" | "Medium" | "Large";
  effort_label: string;
  evidence_links: NextStepEvidenceLink[];
  sources: string[];
  user_status: "active" | "done" | "dismissed";
  needs_recheck: boolean;
  verification_note: string | null;
}

export interface ProjectNextStepsResponse {
  project_id: string;
  project_name: string;
  github_repo: string | null;
  synced_at: string | null;
  summary: string;
  counts: {
    total: number;
    active: number;
    done: number;
    dismissed: number;
  };
  suggestions: NextStepSuggestion[];
}

export type ExplorerNodeType = "person" | "theme" | "pr" | "commit" | "issue" | "file";

export interface ExplorerNode {
  id: string;
  type: ExplorerNodeType;
  label: string;
  subtitle: string;
  url: string | null;
  date: string | null;
  date_start?: string | null;
  date_end?: string | null;
  meta: Record<string, unknown>;
}

export interface ExplorerEdge {
  id: string;
  source: string;
  target: string;
  type: string;
  label: string;
  date: string | null;
  date_start?: string | null;
  date_end?: string | null;
}

export interface ProjectExplorerResponse {
  project_id: string;
  project_name: string;
  github_repo: string | null;
  default_branch: string;
  min_date: string | null;
  max_date: string | null;
  truncated?: boolean;
  mode?: "full" | "compact" | "focus" | "search";
  counts: {
    person: number;
    theme: number;
    pr: number;
    commit: number;
    issue: number;
    file: number;
    edges: number;
  };
  loaded_counts?: {
    person: number;
    theme: number;
    pr: number;
    commit: number;
    issue: number;
    file: number;
    edges: number;
  };
  overview: {
    theme_ids: string[];
    person_ids: string[];
  };
  uncertain_identity_matches?: UncertainIdentityMatch[];
  nodes: ExplorerNode[];
  edges: ExplorerEdge[];
}

export interface VerificationParityCheck {
  check: string;
  expected: string | number;
  actual: string | number;
  status: "pass" | "fail" | "skipped";
  detail: string;
}

export interface VerificationOracleCheck {
  category: string;
  question: string;
  expected: string;
  actual_badge: string | null;
  actual_summary: string;
  proofs_count: number;
  status: "pass" | "fail";
}

export interface ProjectVerificationReport {
  project_id: string;
  project_name: string;
  overall_status: "verified" | "attention";
  summary: {
    parity_passed: number;
    parity_total: number;
    parity_skipped: number;
    oracle_passed: number;
    oracle_total: number;
    accuracy_pct: number;
    hallucination_rate: string;
    jira_issues_count: number;
    github_issues_count: number;
    duration_ms?: number;
  };
  parity_checks: VerificationParityCheck[];
  oracle_qa_checks: VerificationOracleCheck[];
}

export const graphApi = {
  async getProjectOverview(
    workspaceSlug: string,
    projectId: string
  ): Promise<ProjectInsightsOverview> {
    const { data } = await api.get<ProjectInsightsOverview>(
      `/api/v1/workspaces/${workspaceSlug}/graph/${projectId}/overview`
    );
    return data;
  },

  async getProjectTimeline(
    workspaceSlug: string,
    projectId: string
  ): Promise<ProjectTimelineResponse> {
    const { data } = await api.get<ProjectTimelineResponse>(
      `/api/v1/workspaces/${workspaceSlug}/graph/${projectId}/timeline`
    );
    return data;
  },

  async getProjectPeople(
    workspaceSlug: string,
    projectId: string
  ): Promise<ProjectPeopleResponse> {
    const { data } = await api.get<ProjectPeopleResponse>(
      `/api/v1/workspaces/${workspaceSlug}/graph/${projectId}/people`
    );
    return data;
  },

  async getProjectHealth(
    workspaceSlug: string,
    projectId: string
  ): Promise<ProjectHealthResponse> {
    const { data } = await api.get<ProjectHealthResponse>(
      `/api/v1/workspaces/${workspaceSlug}/graph/${projectId}/health`,
      { timeout: 60_000 }
    );
    return data;
  },

  async getProjectNextSteps(
    workspaceSlug: string,
    projectId: string
  ): Promise<ProjectNextStepsResponse> {
    const { data } = await api.get<ProjectNextStepsResponse>(
      `/api/v1/workspaces/${workspaceSlug}/graph/${projectId}/next-steps`,
      { timeout: 60_000 }
    );
    return data;
  },

  async resolveNextStep(
    workspaceSlug: string,
    projectId: string,
    payload: { suggestion_id: string; action: "done" | "dismiss" | "undo" }
  ): Promise<void> {
    await api.post(
      `/api/v1/workspaces/${workspaceSlug}/graph/${projectId}/next-steps/resolve`,
      payload
    );
  },

  async backfillCommitFiles(
    workspaceSlug: string,
    projectId: string
  ): Promise<BackfillFilesResponse> {
    const { data } = await api.post<BackfillFilesResponse>(
      `/api/v1/workspaces/${workspaceSlug}/graph/${projectId}/timeline/backfill-files`,
      undefined,
      { timeout: 120_000 }
    );
    return data;
  },

  async resolveIdentityMatch(
    workspaceSlug: string,
    projectId: string,
    payload: { source_key: string; target_key: string; action: "confirm" | "dismiss" | "undo" }
  ): Promise<void> {
    await api.post(
      `/api/v1/workspaces/${workspaceSlug}/graph/${projectId}/identities/resolve`,
      payload
    );
  },

  async getGraph(workspaceSlug: string, projectId: string): Promise<ProjectGraph> {
    const { data } = await api.get<ProjectGraph>(
      `/api/v1/workspaces/${workspaceSlug}/graph/${projectId}`
    );
    return data;
  },

  async getProjectExplorer(
    workspaceSlug: string,
    projectId: string,
    opts?: { focusId?: string; q?: string; full?: boolean }
  ): Promise<ProjectExplorerResponse> {
    const params: Record<string, string | boolean> = {};
    if (opts?.focusId) params.focus_id = opts.focusId;
    if (opts?.q) params.q = opts.q;
    if (opts?.full) params.full = true;
    const { data } = await api.get<ProjectExplorerResponse>(
      `/api/v1/workspaces/${workspaceSlug}/graph/${projectId}/explorer`,
      { params: Object.keys(params).length ? params : undefined, timeout: 60_000 }
    );
    return data;
  },

  async buildGraph(workspaceSlug: string, projectId: string): Promise<GraphBuildResponse> {
    const { data } = await api.post<GraphBuildResponse>(
      `/api/v1/workspaces/${workspaceSlug}/graph/build/${projectId}`,
      undefined,
      { timeout: 180_000 }
    );
    return data;
  },

  async buildStatus(workspaceSlug: string, jobId: string): Promise<GraphBuildStatus> {
    const { data } = await api.get<GraphBuildStatus>(
      `/api/v1/workspaces/${workspaceSlug}/graph/build/status/${jobId}`
    );
    return data;
  },

  async latestBuildStatus(workspaceSlug: string, projectId: string): Promise<GraphBuildStatus | null> {
    const { data } = await api.get<GraphBuildStatus | null>(
      `/api/v1/workspaces/${workspaceSlug}/graph/build/project/${projectId}/status`
    );
    return data;
  },

  async rebuildGraph(workspaceSlug: string, projectId: string): Promise<GraphBuildResponse> {
    const { data } = await api.post(
      `/api/v1/workspaces/${workspaceSlug}/graph/rebuild/${projectId}`
    );
    return data;
  },

  async verifyProject(
    workspaceSlug: string,
    projectId: string
  ): Promise<ProjectVerificationReport> {
    const { data } = await api.get<ProjectVerificationReport>(
      `/api/v1/workspaces/${workspaceSlug}/graph/${projectId}/verify`,
      { timeout: 60_000 }
    );
    return data;
  },

  async deleteGraph(workspaceSlug: string, projectId: string): Promise<void> {
    await api.delete(`/api/v1/workspaces/${workspaceSlug}/graph/${projectId}`);
  },
};
