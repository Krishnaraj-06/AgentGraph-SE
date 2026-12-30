# Changelog

All notable releases and engineering updates for AgentGraph-SE are documented here.

## [0.2.0] - 2026-12-30

### Added
- **Unified GitHub + Jira Integration (No Jira Account Required):**
  - Read-only public Jira REST API v2 ingestion for allowlisted instances (`issues.apache.org/jira`, `jira.atlassian.com`, `jira.mongodb.org`, `issues.redhat.com`) with commit/PR-referenced key lookup and release/`fixVersions` sprint extraction.
  - Project-level Jira Sprints & Tickets manager (`POST /jira/projects/{project_id}/manual-issue`) on project cards plus curated GitHub + Live Jira presets (`Apache ZooKeeper`, `Apache Ozone`).
- **Human-Friendly & Write-Capable Copilot:**
  - Conversational greeting, humor/roast mode backed by verified repository metrics, and Google Gemini (`GeminiProvider`) LLM support.
  - Live GitHub change & diff tracking (`track_changes`) comparing remote `HEAD` against Postgres state.
  - Safe GitHub commit & Pull Request drafting (`CopilotPendingAction` UI confirmation card + `POST /copilot/execute-action`) requiring explicit user approval before writing to GitHub.
- **Knowledge Graph Scaling & Ground-Truth Verification:**
  - Neo4j `Issue[source=jira]`, `Sprint` (`IN_SPRINT`), `Epic` (`PART_OF_EPIC`), and Commit/PR `REFERENCES` traceability edges.
  - Explorer compact/focus/search modes for large repositories and `verify_project_from_db` parity + oracle test harness (`61` backend unit tests, frontend `tsc`, `next lint`, and `insight-filters.test.ts`).

### Fixed
- **Auth & Token Refresh:** JWT refresh token rotation, empty-bearer/403 cleanup in `api.ts`, and session checks in `WorkspaceAccessGuard`.
- **Ingestion & Rate Limits:** Parallelized GitHub REST/GraphQL fetching, clean README/trail sanitization, accurate error variant styling for rate-limit alerts, and LLM auth failure backoff.

## [0.1.0] - Initial Release
- Initial AgentGraph-SE workspace, PostgreSQL + Neo4j + Qdrant architecture, 6-view Project Intelligence, and AI Copilot foundation.
