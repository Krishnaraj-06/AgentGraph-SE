import re
from urllib.parse import urlsplit

from pydantic import BaseModel, field_validator, model_validator

PUBLIC_JIRA_BASE_PATHS: dict[str, str] = {
    "issues.apache.org": "/jira",
    "jira.atlassian.com": "",
    "jira.mongodb.org": "",
    "issues.redhat.com": "",
}

_JIRA_ISSUE_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,19}-\d{1,8}$")


def validate_jira_site_url(value: str) -> str:
    value = value.strip().rstrip("/")
    parsed = urlsplit(value)
    hostname = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError(
            "Use your Jira Cloud HTTPS site URL (e.g. https://acme.atlassian.net) "
            "or a supported public Jira instance (e.g. https://issues.apache.org/jira)."
        )
    if hostname in PUBLIC_JIRA_BASE_PATHS:
        expected_path = PUBLIC_JIRA_BASE_PATHS[hostname]
        if parsed.path.rstrip("/") != expected_path:
            raise ValueError(
                f"Use the base URL https://{hostname}{expected_path} for this public Jira instance."
            )
        return value
    if hostname.endswith(".atlassian.net") and not parsed.path:
        return value
    raise ValueError(
        "Use your Jira Cloud HTTPS site URL (e.g. https://acme.atlassian.net) "
        "or a supported public Jira instance (e.g. https://issues.apache.org/jira)."
    )


def is_public_jira_site(site_url: str) -> bool:
    parsed = urlsplit(site_url.strip().rstrip("/"))
    return (parsed.hostname or "").lower() in PUBLIC_JIRA_BASE_PATHS


class JiraConnectRequest(BaseModel):
    site_url: str
    email: str = ""
    api_token: str = ""
    public_mode: bool = False

    @field_validator("site_url")
    @classmethod
    def validate_site_url(cls, value: str) -> str:
        return validate_jira_site_url(value)

    @field_validator("email", "api_token")
    @classmethod
    def validate_credentials(cls, value: str) -> str:
        return (value or "").strip()

    @model_validator(mode="after")
    def validate_auth_mode(self) -> "JiraConnectRequest":
        public_host = is_public_jira_site(self.site_url)
        if public_host and not self.email and not self.api_token:
            self.public_mode = True
        if self.public_mode and not public_host:
            raise ValueError(
                "Public read-only Jira mode is only supported for allowlisted public Jira instances."
            )
        if not self.public_mode and (not self.email or not self.api_token):
            raise ValueError("Jira email and API token are required.")
        return self


class JiraLinkProjectRequest(BaseModel):
    project_id: str
    jira_project_key: str
    site_url: str | None = None

    @field_validator("jira_project_key")
    @classmethod
    def normalize_project_key(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not cleaned or not re.match(r"^[A-Z][A-Z0-9_]{0,24}$", cleaned):
            raise ValueError("Jira project key should look like ZOOKEEPER, PROJ, or PAY.")
        return cleaned

    @field_validator("site_url")
    @classmethod
    def validate_optional_site_url(cls, value: str | None) -> str | None:
        if not value or not value.strip():
            return None
        return validate_jira_site_url(value)


class JiraManualIssueRequest(BaseModel):
    issue_key: str
    summary: str
    description: str | None = None
    status: str = "To Do"
    priority: str | None = "Medium"
    issue_type: str | None = "Task"
    assignee: str | None = None
    reporter: str | None = None
    sprint_name: str | None = None
    epic_key: str | None = None
    epic_summary: str | None = None
    story_points: float | None = None
    is_closed: bool = False

    @field_validator("issue_key")
    @classmethod
    def validate_issue_key(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not _JIRA_ISSUE_KEY_RE.match(cleaned):
            raise ValueError("Issue key must match PROJECT-123 (for example ATT-12).")
        return cleaned

    @field_validator("summary")
    @classmethod
    def validate_summary(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Issue summary is required.")
        return cleaned[:500]

    @field_validator("epic_key")
    @classmethod
    def normalize_epic_key(cls, value: str | None) -> str | None:
        if not value or not value.strip():
            return None
        cleaned = value.strip().upper()
        if not _JIRA_ISSUE_KEY_RE.match(cleaned):
            raise ValueError("Epic key must match PROJECT-123 (for example ATT-1).")
        return cleaned[:120]


class JiraManualIssueOut(BaseModel):
    id: str
    issue_key: str
    summary: str
    description: str | None = None
    status: str
    priority: str | None = None
    issue_type: str | None = None
    assignee: str | None = None
    reporter: str | None = None
    sprint_name: str | None = None
    epic_key: str | None = None
    epic_summary: str | None = None
    story_points: float | None = None
    is_closed: bool = False
    url: str | None = None


class JiraSyncResponse(BaseModel):
    project_id: str
    issues_ingested: int
    site_url: str | None = None
    public_mode: bool = False
