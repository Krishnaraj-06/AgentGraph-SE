from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address
from sqlalchemy import text

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.logging import setup_logging
from app.db.neo4j import close_neo4j_driver
from app.db.postgres import Base, engine
from app.db.qdrant import close_qdrant_client, ensure_collection

settings = get_settings()
setup_logging()

limiter = Limiter(key_func=get_remote_address)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.execute(
            text("ALTER TABLE projects ADD COLUMN IF NOT EXISTS default_branch VARCHAR(120)")
        )
        await conn.execute(
            text("ALTER TABLE commits ADD COLUMN IF NOT EXISTS author_login VARCHAR(200)")
        )
        await conn.execute(
            text("ALTER TABLE commits ADD COLUMN IF NOT EXISTS on_default_branch BOOLEAN")
        )
        await conn.execute(
            text("ALTER TABLE commits ADD COLUMN IF NOT EXISTS parent_count INTEGER")
        )
        await conn.execute(
            text("ALTER TABLE pull_requests ADD COLUMN IF NOT EXISTS commit_shas TEXT")
        )
        await conn.execute(
            text("ALTER TABLE pull_requests ADD COLUMN IF NOT EXISTS merge_commit_sha VARCHAR(40)")
        )
        await conn.execute(
            text("ALTER TABLE issues ADD COLUMN IF NOT EXISTS sprint_name VARCHAR(200)")
        )
        await conn.execute(
            text("ALTER TABLE issues ADD COLUMN IF NOT EXISTS epic_key VARCHAR(120)")
        )
        await conn.execute(
            text("ALTER TABLE issues ADD COLUMN IF NOT EXISTS epic_summary VARCHAR(500)")
        )
        await conn.execute(
            text("ALTER TABLE issues ADD COLUMN IF NOT EXISTS story_points FLOAT")
        )
    await ensure_collection()
    yield
    # Shutdown
    await close_neo4j_driver()
    await close_qdrant_client()
    await engine.dispose()


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        docs_url="/api/docs" if settings.DEBUG else None,
        redoc_url="/api/redoc" if settings.DEBUG else None,
        openapi_url="/api/openapi.json" if settings.DEBUG else None,
        lifespan=lifespan,
    )

    # CORS must be first - before any other middleware
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.ALLOWED_ORIGINS,
        allow_origin_regex=(
            r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$"
            if settings.ENVIRONMENT == "development"
            else None
        ),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"],
        allow_headers=["*"],
        expose_headers=["*"],
        max_age=3600,
    )

    # Rate limiter after CORS
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

    app.include_router(api_router, prefix=settings.API_V1_PREFIX)
    return app


app = create_app()
