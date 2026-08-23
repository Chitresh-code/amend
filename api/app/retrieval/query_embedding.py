import httpx
from fastapi import HTTPException
from psycopg import AsyncConnection
from starlette.concurrency import run_in_threadpool

from app.config import settings
from app.ingestion.embeddings import EmbeddingError, embed_batch
from app.retrieval.embedding_index import ResolvedEmbeddingIndex, resolve_embedding_index


async def embed_query_text(
    conn: AsyncConnection, text: str, embedding_model_id: str | None
) -> tuple[ResolvedEmbeddingIndex, list[float]]:
    """Shared by POST /v1/search and POST /v1/query: resolves which built
    index to search, then embeds the query text with the deployment's own
    INGESTION_EMBEDDING_* credentials (PRD §70.4 - switching the active
    embedding index never requires caller-supplied credentials).
    """
    resolved = await resolve_embedding_index(conn, embedding_model_id)

    if (
        resolved.provider != settings.ingestion_embedding_provider
        or resolved.model_id != settings.ingestion_embedding_model_id
    ):
        raise HTTPException(
            status_code=503,
            detail=f"No embedding credentials configured for {resolved.embedding_model_id}",
        )

    try:
        vectors = await run_in_threadpool(
            embed_batch,
            [text],
            provider=resolved.provider,
            model_id=resolved.model_id,
            api_key=settings.ingestion_embedding_api_key,
            dimensions=resolved.dimension,
            base_url=settings.ingestion_embedding_base_url or None,
        )
    except (EmbeddingError, httpx.HTTPStatusError, httpx.TransportError) as exc:
        raise HTTPException(status_code=502, detail="Embedding provider request failed") from exc

    return resolved, vectors[0]
