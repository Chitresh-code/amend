from fastapi import APIRouter, Depends
from psycopg import AsyncConnection

from app.api.dependencies import AuthenticatedCaller, get_current_caller
from app.config import settings
from app.db import get_connection
from app.schemas.models import EmbeddingIndexOption, ModelProviderStatus, ModelsResponse

router = APIRouter(prefix="/v1/models", tags=["models"])


@router.get("", response_model=ModelsResponse)
async def get_models(
    caller: AuthenticatedCaller = Depends(get_current_caller),
    conn: AsyncConnection = Depends(get_connection),
) -> ModelsResponse:
    """PRD §70.2/§70.4. Reports, per enabled provider, whether the caller has
    a credential configured - not a catalog of that provider's valid model
    IDs (ADR 0004): provider SDKs' supported models change too often for
    Amend to maintain an accurate allowlist, so `model_id` is caller-supplied
    free text, validated only by the provider's own response the first time
    it's actually called (POST /v1/query).
    """
    credential_rows = await (
        await conn.execute(
            "SELECT provider, model_id, key_suffix, base_url, is_default "
            "FROM model_credentials WHERE user_id = %s",
            (caller.user_id,),
        )
    ).fetchall()
    credentials_by_provider = {
        provider: (model_id, key_suffix, base_url, is_default)
        for provider, model_id, key_suffix, base_url, is_default in credential_rows
    }

    providers = []
    for provider in settings.enabled_model_providers_list:
        credential = credentials_by_provider.get(provider)
        if credential is None:
            providers.append(ModelProviderStatus(provider=provider, configured=False))
        else:
            model_id, key_suffix, base_url, is_default = credential
            providers.append(
                ModelProviderStatus(
                    provider=provider,
                    configured=True,
                    model_id=model_id,
                    key_suffix=key_suffix,
                    base_url=base_url,
                    is_default=is_default,
                )
            )

    index_rows = await (
        await conn.execute(
            "SELECT embedding_model_id, provider, model_id, is_default "
            "FROM embedding_models WHERE status = 'ready' ORDER BY created_at"
        )
    ).fetchall()
    embedding_indexes = [
        EmbeddingIndexOption(
            embedding_model_id=embedding_model_id,
            provider=provider,
            model_id=model_id,
            is_default=is_default,
        )
        for embedding_model_id, provider, model_id, is_default in index_rows
    ]

    return ModelsResponse(providers=providers, embedding_indexes=embedding_indexes)
