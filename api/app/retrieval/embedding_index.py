from dataclasses import dataclass

from fastapi import HTTPException
from psycopg import AsyncConnection


@dataclass
class ResolvedEmbeddingIndex:
    embedding_model_id: str
    provider: str
    model_id: str
    dimension: int


async def resolve_embedding_index(
    conn: AsyncConnection, embedding_model_id: str | None
) -> ResolvedEmbeddingIndex:
    if embedding_model_id is not None:
        row = await (
            await conn.execute(
                "SELECT embedding_model_id, provider, model_id, dimension, status "
                "FROM embedding_models WHERE embedding_model_id = %s",
                (embedding_model_id,),
            )
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Embedding index not found")
    else:
        row = await (
            await conn.execute(
                "SELECT embedding_model_id, provider, model_id, dimension, status "
                "FROM embedding_models WHERE is_default = true"
            )
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=503, detail="No default embedding index configured")

    resolved_id, provider, model_id, dimension, status = row
    if status != "ready":
        raise HTTPException(status_code=400, detail=f"{resolved_id} is not ready")
    return ResolvedEmbeddingIndex(
        embedding_model_id=resolved_id, provider=provider, model_id=model_id, dimension=dimension
    )
