import httpx
from fastapi import APIRouter, Depends, HTTPException
from psycopg import AsyncConnection
from starlette.concurrency import run_in_threadpool

from app.api.dependencies import AuthenticatedCaller, get_current_caller
from app.config import settings
from app.db import get_connection
from app.graph.db import get_async_driver
from app.ingestion.embeddings import EmbeddingError, embed_batch
from app.retrieval.graph_expansion import expand_candidates
from app.retrieval.supersession import resolve_supersession
from app.retrieval.vector_search import RetrievalError, search_clauses
from app.schemas.search import (
    ClauseSearchResult,
    DocumentRelationship,
    SearchRequest,
    SearchResponse,
    SupersessionNotice,
)

router = APIRouter(prefix="/v1/search", tags=["search"])


async def _resolve_embedding_index(
    conn: AsyncConnection, embedding_model_id: str | None
) -> tuple[str, str, str, int]:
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
    return resolved_id, provider, model_id, dimension


@router.post("", response_model=SearchResponse)
async def search(
    body: SearchRequest,
    _: AuthenticatedCaller = Depends(get_current_caller),
    conn: AsyncConnection = Depends(get_connection),
) -> SearchResponse:
    embedding_model_id, provider, model_id, dimension = await _resolve_embedding_index(
        conn, body.embedding_model_id
    )

    # PRD §70.4: "switching the active embedding index does not require
    # caller-supplied credentials" - the deployment holds exactly one embedding
    # API key (INGESTION_EMBEDDING_*), so the resolved index's provider/model
    # must match it for the query text to be embeddable at all.
    if (
        provider != settings.ingestion_embedding_provider
        or model_id != settings.ingestion_embedding_model_id
    ):
        raise HTTPException(
            status_code=503,
            detail=f"No embedding credentials configured for {embedding_model_id}",
        )

    try:
        vectors = await run_in_threadpool(
            embed_batch,
            [body.query],
            provider=provider,
            model_id=model_id,
            api_key=settings.ingestion_embedding_api_key,
            dimensions=dimension,
            base_url=settings.ingestion_embedding_base_url or None,
        )
    except (EmbeddingError, httpx.HTTPStatusError, httpx.TransportError) as exc:
        raise HTTPException(status_code=502, detail="Embedding provider request failed") from exc

    try:
        matches = await search_clauses(
            conn,
            vectors[0],
            embedding_model_id,
            top_k=body.top_k,
            regulator=body.regulator,
            document_type=body.document_type,
            as_of_date=body.as_of_date,
        )
    except RetrievalError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    results = [
        ClauseSearchResult(
            clause_id=match.clause_id,
            document_id=match.document_id,
            clause_number=match.clause_number,
            heading=match.heading,
            text=match.text,
            score=match.score,
        )
        for match in matches
    ]
    document_relationships: list[DocumentRelationship] = []

    if body.expand_graph and matches:
        expansion = await expand_candidates(get_async_driver(), matches)
        results.extend(
            ClauseSearchResult(
                clause_id=ref.clause_id,
                document_id=ref.document_id,
                clause_number=ref.clause_number,
                heading=ref.heading,
                text=ref.text,
                score=ref.confidence,
                source="graph_reference",
                referenced_from=ref.from_clause_id,
            )
            for ref in expansion.referenced_clauses
        )
        document_relationships = [
            DocumentRelationship(
                document_id=rel.from_document_id,
                relationship_type=rel.relationship_type,
                direction=rel.direction,
                related_document_id=rel.related_document_id,
                related_document_title=rel.related_document_title,
                confidence=rel.confidence,
            )
            for rel in expansion.document_relations
        ]

    if body.resolve_supersession and results:
        # Applies to every result, not just Stage 1 candidates: unlike
        # as_of_date, this is a per-document annotation with no dependency on
        # how a result was discovered, so there is no analogous reason to
        # restrict it to vector-sourced results only.
        supersession_by_document = await resolve_supersession(
            get_async_driver(), [r.document_id for r in results]
        )
        for result in results:
            result.superseded_by = [
                SupersessionNotice(
                    relationship_type=notice.relationship_type,
                    related_document_id=notice.related_document_id,
                    related_document_title=notice.related_document_title,
                    confidence=notice.confidence,
                )
                for notice in supersession_by_document.get(result.document_id, [])
            ]

    return SearchResponse(
        embedding_model_id=embedding_model_id,
        results=results,
        document_relationships=document_relationships,
    )
