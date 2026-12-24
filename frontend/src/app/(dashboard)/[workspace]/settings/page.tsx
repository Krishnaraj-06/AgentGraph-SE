"use client";

import { use, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { GitHubConnectCard } from "@/components/dashboard/github-connect-card";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { jiraApi, type JiraStatus } from "@/lib/jira-api";
import { Users, KeyRound, CheckCircle2 } from "lucide-react";

interface Props {
  params: Promise<{ workspace: string }>;
}

export default function SettingsPage({ params }: Props) {
  const { workspace } = use(params);
  const queryClient = useQueryClient();
  const [siteUrl, setSiteUrl] = useState("");
  const [email, setEmail] = useState("");
  const [apiToken, setApiToken] = useState("");
  const [jiraLoading, setJiraLoading] = useState(false);
  const [jiraError, setJiraError] = useState<string | null>(null);
  const [showJiraForm, setShowJiraForm] = useState(false);

  const { data: jiraStatus = { connected: false } as JiraStatus } = useQuery({
    queryKey: ["jira-status", workspace],
    queryFn: () => jiraApi.status(workspace),
  });

  const connectJira = async () => {
    setJiraLoading(true);
    setJiraError(null);
    try {
      const connected = await jiraApi.connect(workspace, {
        site_url: siteUrl.trim(),
        email: email.trim(),
        api_token: apiToken.trim(),
      });
      queryClient.setQueryData(["jira-status", workspace], connected);
      setApiToken("");
      setShowJiraForm(false);
    } catch (err: unknown) {
      const detail = (err as { response?: { data?: { detail?: string } } })
        ?.response?.data?.detail;
      setJiraError(typeof detail === "string" ? detail : "Could not connect Jira.");
    } finally {
      setJiraLoading(false);
    }
  };

  return (
    <div className="space-y-6 animate-fade-in max-w-2xl">
      <div>
        <h2 className="text-xl font-semibold tracking-tight">Settings</h2>
        <p className="text-sm text-muted-foreground mt-1">
          Manage integrations, team members, and workspace configuration.
        </p>
      </div>

      <div className="space-y-4">
        <h3 className="text-sm font-semibold text-muted-foreground uppercase tracking-wider">
          Integrations
        </h3>
        <GitHubConnectCard workspaceSlug={workspace} />

        <Card>
          <CardHeader className="pb-4">
            <div className="flex items-center gap-3">
              <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-[#0052CC] text-white text-xs font-bold">
                J
              </div>
              <div>
                <CardTitle className="text-sm font-semibold">Jira</CardTitle>
                <p className="text-xs text-muted-foreground">Jira Cloud API token</p>
              </div>
              {jiraStatus.connected && (
                <Badge variant="success" className="ml-auto">
                  <CheckCircle2 className="mr-1 h-3 w-3" />
                  Connected
                </Badge>
              )}
            </div>
          </CardHeader>
          <CardContent className="space-y-3">
            {jiraStatus.connected && !showJiraForm ? (
              <div className="flex items-center gap-2 rounded-lg bg-muted px-3 py-2">
                <span className="text-sm font-medium">{jiraStatus.account}</span>
                <a
                  href={jiraStatus.site_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="ml-auto text-xs underline"
                >
                  Jira site
                </a>
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => {
                    setSiteUrl(jiraStatus.site_url ?? "");
                    setEmail(jiraStatus.account ?? "");
                    setShowJiraForm(true);
                  }}
                >
                  Reconnect
                </Button>
              </div>
            ) : (
              <>
                <Alert variant="info">
                  Use a Jira Cloud site URL, account email, and an API token. The token is
                  stored with this workspace integration and never displayed after saving.
                  Create tokens at{" "}
                  <a
                    href="https://id.atlassian.com/manage-profile/security/api-tokens"
                    target="_blank"
                    rel="noopener noreferrer"
                    className="font-medium underline underline-offset-2"
                  >
                    Atlassian account security
                  </a>.
                </Alert>
                {jiraError && <Alert variant="error">{jiraError}</Alert>}
                <Input
                  type="url"
                  placeholder="https://your-company.atlassian.net"
                  value={siteUrl}
                  onChange={(event) => setSiteUrl(event.target.value)}
                />
                <Input
                  type="email"
                  placeholder="Jira account email"
                  value={email}
                  onChange={(event) => setEmail(event.target.value)}
                />
                <Input
                  type="password"
                  placeholder="Jira API token"
                  value={apiToken}
                  onChange={(event) => setApiToken(event.target.value)}
                />
                <Button
                  onClick={connectJira}
                  loading={jiraLoading}
                  disabled={!siteUrl.trim() || !email.trim() || !apiToken.trim()}
                >
                  {jiraStatus.connected ? "Reconnect Jira" : "Connect Jira"}
                </Button>
              </>
            )}
          </CardContent>
        </Card>
      </div>

      <div className="space-y-4">
        <h3 className="text-sm font-semibold text-muted-foreground uppercase tracking-wider">
          Workspace
        </h3>

        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="text-sm font-medium flex items-center gap-2">
              <Users className="h-4 w-4 text-muted-foreground" />
              Team Members
            </CardTitle>
          </CardHeader>
          <CardContent>
            <p className="text-sm text-muted-foreground">
              Team member management coming soon.
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="text-sm font-medium flex items-center gap-2">
              <KeyRound className="h-4 w-4 text-muted-foreground" />
              API Keys
            </CardTitle>
          </CardHeader>
          <CardContent>
            <p className="text-sm text-muted-foreground">
              API key management coming soon.
            </p>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
