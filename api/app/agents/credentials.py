from dataclasses import dataclass
from uuid import UUID

from psycopg import AsyncConnection

from app.credentials import decrypt_key


class CredentialNotConfiguredError(Exception):
    def __init__(self, provider: str):
        self.provider = provider
        super().__init__(f"No credential configured for provider: {provider}")


@dataclass
class ResolvedCredential:
    provider: str
    model_id: str
    api_key: str
    base_url: str | None


async def resolve_credential(
    conn: AsyncConnection, user_id: UUID, provider: str
) -> ResolvedCredential:
    """PRD §70.2/§70.3. Decrypts the caller's stored key for the duration of
    this call only; the caller passes it straight into `build_model` and must
    not retain, log, or persist it (CODING_STANDARDS.md security rules).
    """
    row = await (
        await conn.execute(
            "SELECT model_id, encrypted_key, base_url FROM model_credentials "
            "WHERE user_id = %s AND provider = %s",
            (user_id, provider),
        )
    ).fetchone()
    if row is None:
        raise CredentialNotConfiguredError(provider)

    model_id, encrypted_key, base_url = row
    return ResolvedCredential(
        provider=provider,
        model_id=model_id,
        api_key=decrypt_key(encrypted_key),
        base_url=base_url,
    )
