import time
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from psycopg import AsyncConnection
from psycopg.types.json import Json

from app.agents.answer_agent import AnswerEvidence, AnswerOutput, generate_answer
from app.agents.credentials import CredentialNotConfiguredError, resolve_credential
from app.agents.models import build_model
from app.agents.query_agent import ConversationTurnContext, QueryIntent, understand_query
from app.api.dependencies import AuthenticatedCaller, get_current_caller
from app.config import settings
from app.db import get_connection
from app.graph.db import get_async_driver
from app.pipeline.run_query import QueryResult, run_query
from app.retrieval.query_embedding import embed_query_text
from app.schemas.query import (
    CitationResponse,
    ConfidenceResponse,
    DocumentSummaryResponse,
    QueryRequest,
    QueryResponse,
)

router = APIRouter(prefix="/v1/query", tags=["query"])

MODEL_REQUIRED_ERROR = {
    "error": "model_required",
    "message": (
        "No model specified. Include `model.provider` and `model.model_id` in the request, "
        "choosing from the credentials you have configured (see GET /v1/models)."
    ),
}


async def _load_conversation(
    conn: AsyncConnection, user_id: UUID, conversation_id: UUID
) -> tuple[UUID, int]:
    row = await (
        await conn.execute(
            "SELECT conversation_id FROM conversations WHERE conversation_id = %s AND user_id = %s",
            (conversation_id, user_id),
        )
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Conversation not found")

    count_row = await (
        await conn.execute(
            "SELECT count(*) FROM conversation_turns WHERE conversation_id = %s",
            (conversation_id,),
        )
    ).fetchone()
    assert count_row is not None
    return row[0], count_row[0]


async def _load_prior_turns(
    conn: AsyncConnection, conversation_id: UUID, limit: int
) -> list[ConversationTurnContext]:
    rows = await (
        await conn.execute(
            "SELECT question, answer FROM conversation_turns WHERE conversation_id = %s "
            "ORDER BY turn_index DESC LIMIT %s",
            (conversation_id, limit),
        )
    ).fetchall()
    return [ConversationTurnContext(question=q, answer=a) for q, a in reversed(rows)]


async def _create_conversation(conn: AsyncConnection, user_id: UUID, query: str) -> UUID:
    title = query if len(query) <= 120 else query[:117] + "..."
    row = await (
        await conn.execute(
            "INSERT INTO conversations (user_id, title) VALUES (%s, %s) RETURNING conversation_id",
            (user_id, title),
        )
    ).fetchone()
    assert row is not None
    conversation_id: UUID = row[0]
    return conversation_id


def _to_response(result: QueryResult, conversation_id: UUID) -> QueryResponse:
    return QueryResponse(
        answer=result.answer,
        citations=[
            CitationResponse(
                document_id=c.document_id,
                document_title=c.document_title,
                regulator=c.regulator,
                reference_number=c.reference_number,
                publication_date=c.publication_date,
                clause_id=c.clause_id,
                clause_number=c.clause_number,
                clause_text=c.clause_text,
                status=c.status,
                page=c.page,
                source_url=c.source_url,
            )
            for c in result.citations
        ],
        applicable_documents=[
            DocumentSummaryResponse(
                document_id=d.document_id,
                title=d.title,
                regulator=d.regulator,
                reference_number=d.reference_number,
            )
            for d in result.applicable_documents
        ],
        regulatory_history=[
            DocumentSummaryResponse(
                document_id=d.document_id,
                title=d.title,
                regulator=d.regulator,
                reference_number=d.reference_number,
            )
            for d in result.regulatory_history
        ],
        contradictions=[],
        confidence=ConfidenceResponse(
            overall=result.confidence.overall,
            citation_coverage=result.confidence.citation_coverage,
            temporal_validity=result.confidence.temporal_validity,
        ),
        conversation_id=str(conversation_id),
    )


@router.post("", response_model=QueryResponse)
async def query(
    body: QueryRequest,
    caller: AuthenticatedCaller = Depends(get_current_caller),
    conn: AsyncConnection = Depends(get_connection),
) -> QueryResponse:
    if body.model is None:
        raise HTTPException(status_code=400, detail=MODEL_REQUIRED_ERROR)
    if body.model.provider not in settings.enabled_model_providers_list:
        raise HTTPException(status_code=400, detail=f"Unsupported provider: {body.model.provider}")

    # Both checks below are read-only (conversation ownership, credential
    # presence) and run before creating anything or constructing a provider
    # SDK client - a request that fails one of them leaves no trace, not an
    # orphaned empty conversation.
    if body.conversation_id is not None:
        conversation_id, next_turn_index = await _load_conversation(
            conn, caller.user_id, body.conversation_id
        )
        prior_turns = await _load_prior_turns(
            conn, conversation_id, settings.conversation_context_turns
        )
    else:
        conversation_id, next_turn_index, prior_turns = None, 0, []

    try:
        credential = await resolve_credential(conn, caller.user_id, body.model.provider)
    except CredentialNotConfiguredError as exc:
        raise HTTPException(
            status_code=424,
            detail=f"No credential configured for {exc.provider}. Configure one via "
            "POST /v1/credentials.",
        ) from exc

    if conversation_id is None:
        conversation_id = await _create_conversation(conn, caller.user_id, body.query)

    model = build_model(
        provider=body.model.provider,
        model_id=body.model.model_id,
        api_key=credential.api_key,
        base_url=credential.base_url,
    )

    embedding_model_id = body.retrieval.embedding_model_id if body.retrieval else None
    resolved_index, query_vector = await embed_query_text(conn, body.query, embedding_model_id)

    async def understand(q: str, turns: list[ConversationTurnContext]) -> QueryIntent:
        return await understand_query(model, q, turns)

    async def generate(q: str, intent: QueryIntent, evidence: list[AnswerEvidence]) -> AnswerOutput:
        return await generate_answer(model, q, intent, evidence)

    started_at = time.monotonic()
    result = await run_query(
        conn,
        get_async_driver(),
        query=body.query,
        regulator=body.regulator,
        as_of_date=body.as_of_date,
        prior_turns=prior_turns,
        query_vector=query_vector,
        embedding_model_id=resolved_index.embedding_model_id,
        understand=understand,
        generate=generate,
    )
    latency_ms = round((time.monotonic() - started_at) * 1000)

    # token_usage is left NULL: extracting it needs a Strands HookProvider
    # (ADR 0001) reading each model call's AgentResult.metrics, which is
    # separate follow-up work from this PR's scope (ADR 0005).
    telemetry_row = await (
        await conn.execute(
            """
            INSERT INTO query_telemetry
                (user_id, intent, extracted_entities, extracted_concepts, requested_date,
                 model_provider, model_id, embedding_model_id, vector_candidates,
                 graph_candidates, validated_evidence, final_citations, latency_ms)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING query_id
            """,
            (
                caller.user_id,
                result.intent.intent,
                Json(result.intent.entities),
                Json(result.intent.concepts),
                body.as_of_date,
                body.model.provider,
                body.model.model_id,
                resolved_index.embedding_model_id,
                result.vector_candidate_count,
                result.graph_candidate_count,
                result.validated_evidence_count,
                Json([c.clause_id for c in result.citations]),
                latency_ms,
            ),
        )
    ).fetchone()
    assert telemetry_row is not None
    query_id = telemetry_row[0]

    await conn.execute(
        "INSERT INTO conversation_turns (conversation_id, turn_index, query_id, question, answer) "
        "VALUES (%s, %s, %s, %s, %s)",
        (conversation_id, next_turn_index, query_id, body.query, result.answer),
    )
    await conn.execute(
        "UPDATE conversations SET last_active_at = now() WHERE conversation_id = %s",
        (conversation_id,),
    )

    return _to_response(result, conversation_id)
