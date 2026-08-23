from fastapi import APIRouter, Depends, HTTPException
from psycopg import AsyncConnection

from app.api.dependencies import AuthenticatedCaller, get_current_caller
from app.db import get_connection
from app.graph.db import get_async_driver
from app.retrieval.graph_expansion import expand_candidates
from app.retrieval.query_embedding import embed_query_text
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


@router.post("", response_model=SearchResponse)
async def search(
    body: SearchRequest,
    _: AuthenticatedCaller = Depends(get_current_caller),
    conn: AsyncConnection = Depends(get_connection),
) -> SearchResponse:
    resolved, query_vector = await embed_query_text(conn, body.query, body.embedding_model_id)
    embedding_model_id = resolved.embedding_model_id

    try:
        matches = await search_clauses(
            conn,
            query_vector,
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
