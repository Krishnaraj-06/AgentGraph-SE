import jwt
import pytest

from app.core.config import Settings
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    verify_password,
)


def test_password_hashing_and_verification():
    hashed = hash_password("s3cr3t-passphrase")
    assert hashed != "s3cr3t-passphrase"
    assert verify_password("s3cr3t-passphrase", hashed) is True
    assert verify_password("wrong-passphrase", hashed) is False


def test_jwt_access_and_refresh_tokens():
    access = create_access_token("user-123", extra={"role": "owner"})
    decoded_access = decode_token(access)
    assert decoded_access["sub"] == "user-123"
    assert decoded_access["type"] == "access"
    assert decoded_access["role"] == "owner"

    refresh = create_refresh_token("user-123")
    decoded_refresh = decode_token(refresh)
    assert decoded_refresh["sub"] == "user-123"
    assert decoded_refresh["type"] == "refresh"

    with pytest.raises(jwt.PyJWTError):
        decode_token("not-a-valid-jwt")


def test_settings_database_urls():
    cfg = Settings(
        SECRET_KEY="x" * 32,
        POSTGRES_USER="ag",
        POSTGRES_PASSWORD="pw",
        POSTGRES_HOST="db",
        POSTGRES_PORT=5432,
        POSTGRES_DB="agentgraph",
        NEO4J_PASSWORD="neo",
    )
    assert cfg.DATABASE_URL == "postgresql+asyncpg://ag:pw@db:5432/agentgraph"
    assert cfg.DATABASE_URL_SYNC == "postgresql+psycopg2://ag:pw@db:5432/agentgraph"


@pytest.mark.asyncio
async def test_missing_bearer_returns_401_and_refresh_issues_tokens():
    import uuid
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from fastapi import HTTPException
    from app.api.deps import get_current_user
    from app.api.v1.endpoints.auth import refresh_session
    from app.schemas.auth import RefreshTokenRequest

    with pytest.raises(HTTPException) as exc_info:
        await get_current_user(credentials=None, db=AsyncMock())
    assert exc_info.value.status_code == 401

    uid = uuid.uuid4()
    db = AsyncMock()
    db.execute = AsyncMock(
        return_value=SimpleNamespace(
            scalar_one_or_none=lambda: SimpleNamespace(id=uid, is_active=True)
        )
    )
    tok = create_refresh_token(str(uid))
    res = await refresh_session(RefreshTokenRequest(refresh_token=tok), db=db)
    assert decode_token(res.access_token)["type"] == "access"
    assert decode_token(res.refresh_token)["type"] == "refresh"

    wrong_type = create_access_token(str(uid))
    with pytest.raises(HTTPException) as bad_exc:
        await refresh_session(RefreshTokenRequest(refresh_token=wrong_type), db=db)
    assert bad_exc.value.status_code == 401
