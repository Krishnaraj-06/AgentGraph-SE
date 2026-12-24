from pydantic import BaseModel, field_validator
from urllib.parse import urlsplit


class JiraConnectRequest(BaseModel):
    site_url: str
    email: str
    api_token: str

    @field_validator("site_url")
    @classmethod
    def validate_site_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        parsed = urlsplit(value)
        hostname = (parsed.hostname or "").lower()
        if (
            parsed.scheme != "https"
            or not hostname.endswith(".atlassian.net")
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or parsed.path
        ):
            raise ValueError("Use your Jira Cloud HTTPS site URL, e.g. https://acme.atlassian.net.")
        return value

    @field_validator("email", "api_token")
    @classmethod
    def validate_credentials(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Jira email and API token are required.")
        return value


class JiraLinkProjectRequest(BaseModel):
    project_id: str
    jira_project_key: str


class JiraSyncResponse(BaseModel):
    project_id: str
    issues_ingested: int
