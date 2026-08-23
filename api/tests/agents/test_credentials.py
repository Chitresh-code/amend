import psycopg
import pytest
import pytest_asyncio

from app.agents.credentials import CredentialNotConfiguredError, resolve_credential
from app.config import settings
from app.credentials import encrypt_key, key_suffix


@pytest_asyncio.fixture
async def async_db_conn():
    conn = await psycopg.AsyncConnection.connect(settings.postgres_dsn, autocommit=True)
    try:
        yield conn
    finally:
        await conn.close()


@pytest.mark.asyncio
async def test_resolve_credential_decrypts_stored_key(db_conn, seed_user, async_db_conn):
    user_id = seed_user()
    db_conn.execute(
        "INSERT INTO model_credentials (user_id, provider, model_id, encrypted_key, key_suffix, "
        "base_url, is_default) VALUES (%s, 'anthropic', 'claude-sonnet-4-5', %s, %s, NULL, true)",
        (user_id, encrypt_key("sk-ant-secret"), key_suffix("sk-ant-secret")),
    )

    credential = await resolve_credential(async_db_conn, user_id, "anthropic")

    assert credential.provider == "anthropic"
    assert credential.model_id == "claude-sonnet-4-5"
    assert credential.api_key == "sk-ant-secret"
    assert credential.base_url is None


@pytest.mark.asyncio
async def test_resolve_credential_raises_when_not_configured(seed_user, async_db_conn):
    user_id = seed_user()

    with pytest.raises(CredentialNotConfiguredError):
        await resolve_credential(async_db_conn, user_id, "anthropic")
