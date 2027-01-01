# AgentGraph-SE

**A Multi-Agent Knowledge Graph Framework for AI-Driven Software Engineering Intelligence**

---

## 1. Project Overview

AgentGraph-SE is a full-stack Software Engineering Intelligence platform built with FastAPI, PostgreSQL, Neo4j, Qdrant, and Next.js. It ingests repository metadata (commits, pull requests, files, contributors) from GitHub into structured relational storage and constructs a Neo4j Engineering Knowledge Graph for workspace-scoped exploration and downstream AI analysiss.

---

## 2. Problem Statement

Engineering telemetry is fragmented across git history, pull requests, issues, and codebases. Raw commit logs alone make it difficult to reason about contributor ownership, file change hotspots, and cross-artifact relationships. AgentGraph-SE normalizes repository history into PostgreSQL and projects it into a Neo4j graph so queries over relationships and workspace metrics run cleanly behind authenticated multi-tenant APIs.

---

## 3. Key Features

- **Multi-Tenant Workspace & JWT Auth (`auth.py`, `security.py`)**: `bcrypt` password hashing, JWT access/refresh tokens, and workspace-scoped membership guards (`get_workspace_member`).
- **Concurrency-Safe GitHub Ingestion (`ingestion/`)**: Bounded-concurrency GitHub REST client (`GitHubClient`), duplicate-SHA deduplication, and PostgreSQL advisory transaction locks (`pg_advisory_xact_lock`) preventing overlapping project syncs.
- **Batched Knowledge Graph Builder (`graph/service.py`)**: Constructs and rebuilds Neo4j nodes and relationships (`Project`, `Developer`, `Commit`, `PullRequest`, `File`) using bounded batch writes (`GRAPH_WRITE_BATCH_SIZE`).
- **Multi-Store Persistence**: PostgreSQL (async SQLAlchemy + Alembic migrations), Neo4j 5 (knowledge graph), Qdrant (vector store initialization), and Redis 7 in Docker Compose.
- **Next.js App Router Dashboard (`frontend/`)**: Workspace switcher, GitHub connection card, project management, overview metrics, and graph exploration UI.

---

## 4. Architecture Diagram

```mermaid
flowchart LR
    UI["Next.js 15 Frontend<br/>(frontend/src/app/*)"] -->|REST + JWT + Rate Limiting| API["FastAPI Backend<br/>(backend/app/main.py)"]
    API -->|GitHub REST API| GH["GitHubIngestionService<br/>(Bounded Concurrency)"]
    API -->|Async SQLAlchemy| PG[("PostgreSQL 16<br/>Workspaces & Telemetry")]
    API -->|Batched Cypher Writes| Neo4j[("Neo4j 5<br/>Engineering Knowledge Graph")]
    API -->|Collection Lifecycle| Qdrant[("Qdrant<br/>Vector Store")]
```

---

## 5. System Workflow

```mermaid
sequenceDiagram
    participant User as Workspace Owner
    participant API as FastAPI (/api/v1)
    participant PG as PostgreSQL
    participant GH as GitHub API
    participant Neo as Neo4j

    User->>API: POST /auth/register & POST /auth/login
    API-->>User: JWT access + refresh tokens
    User->>API: POST /workspaces/{slug}/github/connect
    API->>PG: Store Integration + fetch accessible repos
    User->>API: POST /workspaces/{slug}/github/sync/{project_id}
    API->>PG: Acquire pg_advisory_xact_lock(project_id)
    API->>GH: Fetch commits, details & PRs (bounded concurrency)
    API->>PG: Persist deduplicated Commit & PullRequest rows
    User->>API: POST /workspaces/{slug}/graph/build/{project_id}
    API->>PG: Read normalized engineering records
    API->>Neo: Write graph nodes & edges in bounded batches
    API-->>User: Graph build stats
```

---

## 6. Technology Stack

| Layer | Technology |
| :--- | :--- |
| **Frontend** | Next.js 15, React 19, TypeScript, Tailwind CSS, TanStack Query, Zustand |
| **Backend** | Python 3.12, FastAPI, SQLAlchemy (asyncpg), Alembic, Pydantic Settings, `slowapi` |
| **Structured DB** | PostgreSQL 16 |
| **Knowledge Graph** | Neo4j 5 (`apoc`) |
| **Vector DB & Cache** | Qdrant, Redis 7 |
| **Testing & CI** | `pytest`, `pytest-asyncio`, `ruff`, `pyright`, GitHub Actions (`.github/workflows/ci.yml`) |
| **Infrastructure** | Docker, Docker Compose, Nginx config (`infra/nginx/`) |

---

## 7. Repository Structure

```text
AgentGraph-SE/
├── .github/workflows/ci.yml      # Backend (ruff, pyright, pytest + Postgres) & Frontend CI
├── backend/
│   ├── alembic/                  # Database schema migrations
│   ├── app/
│   │   ├── api/v1/endpoints/     # auth, projects, github, graph, overview, health
│   │   ├── core/                 # config, logging, security (bcrypt + JWT), llm
│   │   ├── db/                   # postgres, neo4j, qdrant clients
│   │   ├── graph/                # GraphSchema & batched GraphConstructionService
│   │   ├── ingestion/            # GitHubClient & GitHubIngestionService
│   │   ├── models/               # SQLAlchemy ORM models
│   │   ├── schemas/              # Pydantic request/response schemas
│   │   └── main.py               # FastAPI app factory & lifespan hooks
│   ├── tests/                    # Pytest unit & API test suites
│   ├── pyproject.toml
│   └── requirements.txt
├── frontend/
│   ├── src/app/                  # Auth & workspace dashboard routes
│   ├── src/components/           # Layout, workspace guard, GitHub connect UI
│   ├── src/lib/                  # Typed API clients & Zustand store
│   └── .env.local.example
├── docs/architecture.md
├── docker-compose.yml
├── .env.example
└── LICENSE
```

---

## 8. Installation & Configuration

### Prerequisites
- Docker Desktop (recommended for Postgres + Neo4j + Qdrant + Redis)
- Python 3.12+ and Node.js 20+ (for local development)

### Setup

```bash
git clone https://github.com/Krishnaraj-06/AgentGraph-SE.git
cd AgentGraph-SE
cp .env.example .env
cp frontend/.env.local.example frontend/.env.local
```

### Key Environment Variables

| Variable | Description |
| :--- | :--- |
| `SECRET_KEY` | JWT signing secret |
| `ALLOWED_ORIGINS` | Allowed CORS origins (e.g., `["http://localhost:3000"]`) |
| `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | PostgreSQL connection settings |
| `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD` | Neo4j Bolt URI and credentials |
| `QDRANT_HOST`, `QDRANT_PORT`, `QDRANT_COLLECTION` | Qdrant vector collection settings |
| `LLM_PROVIDER`, `OPENAI_API_KEY` (or `ANTHROPIC_API_KEY` / Ollama / Bedrock) | Optional LLM configuration |
| `NEXT_PUBLIC_API_URL` | Frontend API URL (`frontend/.env.local`) |

---

## 9. Running Instructions

```bash
# Start full stack via Docker Compose
docker compose up -d

# Or run backend locally:
cd backend
pip install -r requirements.txt -r requirements-dev.txt
uvicorn app.main:app --reload

# And frontend locally:
cd frontend
npm install && npm run dev
```

* Frontend: `http://localhost:3000`
* Backend Health: `http://localhost:8000/api/v1/health`
* Swagger Docs (`DEBUG=true` only): `http://localhost:8000/api/docs`

---

## 10. API Documentation (`/api/v1`)

| Domain | Endpoints | Auth |
| :--- | :--- | :--- |
| **Health** | `GET /health` | Public |
| **Auth & Workspaces** | `POST /auth/register`, `POST /auth/login`, `GET /auth/me`, `POST /auth/workspaces`, `GET /auth/workspaces` | Public (register/login) / JWT |
| **Projects** | `GET /workspaces/{slug}/projects`, `POST /workspaces/{slug}/projects`, `GET /workspaces/{slug}/projects/{id}` | Workspace Member |
| **GitHub Sync** | `POST .../github/connect`, `GET .../github/status`, `POST .../github/link-repo`, `POST .../github/sync/{id}`, `GET .../github/sync-status/{id}` | Workspace Member |
| **Knowledge Graph** | `POST .../graph/build/{id}`, `POST .../graph/rebuild/{id}`, `GET .../graph/{id}`, `DELETE .../graph/{id}` | Workspace Member |
| **Overview** | `GET /workspaces/{slug}/overview` | Workspace Member |

---

## 11. Testing Instructions

```bash
cd backend
pytest -v
```

Tests cover bounded-concurrency GitHub ingestion, duplicate SHA deduplication, batched Neo4j graph writes, health endpoint verification, password hashing/JWT tokens, and database URL configuration.

---

## 12. Engineering Decisions

```
AgentGraph-SE/
├── backend/
│   ├── app/
│   │   ├── api/v1/endpoints/   # REST endpoints
│   │   ├── core/               # Config, security, LLM abstraction
│   │   ├── db/                 # PostgreSQL, Neo4j, Qdrant clients
│   │   ├── models/             # SQLAlchemy ORM models
│   │   ├── schemas/            # Pydantic request/response schemas
│   │   ├── agents/             # Multi-agent system (planned)
│   │   ├── graph/              # Knowledge graph build, progress, and retrieval
│   │   └── ingestion/          # GitHub and Jira ingestion
│   └── tests/
├── frontend/
│   └── src/
│       ├── app/                # Next.js App Router pages
│       ├── components/         # UI components
│       ├── lib/                # API client, store, utilities
│       └── types/              # TypeScript types
├── infra/
│   ├── nginx/
│   └── postgres/
├── docs/
├── docker-compose.yml
└── .env.example
```

---

## 13. Architecture Reference

Detailed service notes are available in [docs/architecture.md](docs/architecture.md).

## GitHub Issues, Jira, and Graph Builds

- GitHub sync stores repository commits, pull requests, and issues.
- Connect Jira Cloud in workspace Settings with the site URL, account email, and an Atlassian API token.
- Link a Jira project key from the Projects page, then sync its issues.
- Graph builds run as background jobs. The Projects page shows progress and failures and restores the latest job status after a refresh.
- Commit and pull-request messages that reference a synced issue key create `REFERENCES` relationships in the graph.

---

## 14. Limitations & Future Improvements

- [x] Project scaffold — all services running
- [x] GitHub ingestion pipeline (commits, pull requests, and issues)
- [x] Jira Cloud issue ingestion
- [x] Knowledge Graph construction (including issue references and build progress)
- [ ] Vector embedding pipeline
- [ ] Repository Agent
- [ ] Sprint/Project Agent
- [ ] Risk & Reasoning Agent
- [ ] AI Copilot (live)
- [ ] Engineering Timeline
- [ ] Dependency Impact Analysis
- [ ] What-If Analysis
