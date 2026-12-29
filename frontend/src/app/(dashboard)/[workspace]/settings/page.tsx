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
import {
  CheckCircle2,
  Cpu,
  KeyRound,
  Network,
  ShieldCheck,
  Users,
} from "lucide-react";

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
    <div className="max-w-5xl mx-auto space-y-5 animate-fade-in">
      <div>
        <h2 className="text-xl font-semibold tracking-tight text-foreground">
          Workspace Settings
        </h2>
        <p className="text-sm text-muted-foreground mt-0.5">
          Configure external trackers, inspect graph engine readiness, and manage repository permissions.
        </p>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-[minmax(0,1.2fr)_minmax(0,0.8fr)] gap-5 items-start">
        {/* Left: Tracker Integrations */}
        <div className="space-y-4">
          <h3 className="text-xs font-semibold text-muted-foreground uppercase tracking-wider">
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
                  <CardTitle className="text-sm font-semibold">Jira Cloud</CardTitle>
                  <p className="text-xs text-muted-foreground">Sprint &amp; issue tracking sync</p>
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
                    Use a Jira Cloud site URL, account email, and API token. Generate tokens at{" "}
                    <a
                      href="https://id.atlassian.com/manage-profile/security/api-tokens"
                      target="_blank"
                      rel="noopener noreferrer"
                      className="font-medium underline underline-offset-2"
                    >
                      Atlassian security settings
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

        {/* Right: Capabilities, Permissions & Workspace Controls */}
        <div className="space-y-4">
          <h3 className="text-xs font-semibold text-muted-foreground uppercase tracking-wider">
            Engine &amp; Access
          </h3>

          <Card
            style={{
              borderTopWidth: "3px",
              borderTopColor: "var(--theme-cobalt)",
            }}
          >
            <CardHeader className="pb-2.5">
              <CardTitle className="text-sm font-semibold flex items-center gap-2">
                <ShieldCheck className="h-4 w-4 text-[var(--theme-cobalt)]" />
                Recommended GitHub Scopes
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-2.5 text-xs text-muted-foreground leading-relaxed">
              <p>
                To unlock full branch protection inspection and pull-request history across private or large repositories:
              </p>
              <ul className="space-y-1.5 text-foreground/90">
                <li className="flex items-start gap-2">
                  <code className="rounded bg-secondary px-1.5 py-0.5 font-mono text-[11px] shrink-0">repo</code>
                  <span>Reads commits, PR reviews, commit file diffs, README, and private repos.</span>
                </li>
                <li className="flex items-start gap-2">
                  <code className="rounded bg-secondary px-1.5 py-0.5 font-mono text-[11px] shrink-0">Administration (Read)</code>
                  <span>For fine-grained PATs, lets GitHub Health inspect branch protection rulesets cleanly.</span>
                </li>
              </ul>
            </CardContent>
          </Card>

          <Card>
            <CardHeader className="pb-2.5">
              <CardTitle className="text-sm font-semibold flex items-center gap-2">
                <Cpu className="h-4 w-4 text-[var(--theme-forest)]" />
                Indexing &amp; Graph Scale
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-2 text-xs text-muted-foreground leading-relaxed">
              <div className="flex items-center justify-between py-1 border-b border-border/60">
                <span>Commit &amp; PR Pagination</span>
                <strong className="text-foreground font-mono">Up to 5,000 items</strong>
              </div>
              <div className="flex items-center justify-between py-1 border-b border-border/60">
                <span>Neo4j Graph Index &amp; Coupling</span>
                <strong className="text-foreground font-mono">Enabled</strong>
              </div>
              <div className="flex items-center justify-between py-1">
                <span>README &amp; Language Enrichment</span>
                <strong className="text-foreground font-mono">Automatic on Sync</strong>
              </div>
            </CardContent>
          </Card>

          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-1 gap-3">
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-xs font-semibold flex items-center gap-2">
                  <Users className="h-3.5 w-3.5 text-muted-foreground" />
                  Team Access
                </CardTitle>
              </CardHeader>
              <CardContent>
                <p className="text-xs text-muted-foreground">
                  Workspace <code className="font-mono text-foreground">{workspace}</code> members share synced repos and saved views.
                </p>
              </CardContent>
            </Card>

            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-xs font-semibold flex items-center gap-2">
                  <KeyRound className="h-3.5 w-3.5 text-muted-foreground" />
                  API Tokens
                </CardTitle>
              </CardHeader>
              <CardContent>
                <p className="text-xs text-muted-foreground">
                  External workspace API keys coming soon.
                </p>
              </CardContent>
            </Card>
          </div>
        </div>
      </div>
    </div>
  );
}
