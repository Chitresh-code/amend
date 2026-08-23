from datetime import UTC, datetime

import psycopg
import pytest
import pytest_asyncio
from neo4j import AsyncGraphDatabase
from pgvector.psycopg import register_vector

from app.agents.answer_agent import AnswerOutput, CitationRef
from app.agents.query_agent import QueryIntent
from app.config import settings
from app.pipeline.run_query import INSUFFICIENT_EVIDENCE_MESSAGE, run_query

EMBEDDING_MODEL_ID = "openai:text-embedding-3-large"


@pytest_asyncio.fixture
async def async_db_conn():
    conn = await psycopg.AsyncConnection.connect(settings.postgres_dsn, autocommit=True)
    try:
        yield conn
    finally:
        await conn.close()


@pytest_asyncio.fixture
async def async_neo4j_driver():
    driver = AsyncGraphDatabase.driver(
        settings.neo4j_uri, auth=(settings.neo4j_user, settings.neo4j_password)
    )
    try:
        yield driver
    finally:
        await driver.close()


def _vector(*, first: float) -> list[float]:
    return [first, 0.0] + [0.0] * 1534


def _seed_ready_index(db_conn) -> None:
    db_conn.execute(
        "INSERT INTO embedding_models (embedding_model_id, provider, model_id, dimension, "
        "status, table_name, is_default) VALUES (%s, 'openai', 'text-embedding-3-large', 1536, "
        "'ready', 'clause_embeddings_openai_text_embedding_3_large', true)",
        (EMBEDDING_MODEL_ID,),
    )


def _seed_clause(db_conn, *, clause_id: str, document_id: str, text: str) -> None:
    db_conn.execute(
        """
        INSERT INTO documents
            (document_id, regulator, document_type, title, source_url, source_checksum,
             retrieved_at, parser_version, ingestion_version)
        VALUES (%(document_id)s, 'RBI', 'circular', 'Doc', 'https://rbi.org.in/x.pdf', 'a',
                %(now)s, '1.0.0', '1.0.0')
        ON CONFLICT (document_id) DO NOTHING
        """,
        {"document_id": document_id, "now": datetime.now(UTC)},
    )
    db_conn.execute(
        "INSERT INTO clauses (clause_id, document_id, clause_number, text) "
        "VALUES (%s, %s, '1', %s)",
        (clause_id, document_id, text),
    )
    register_vector(db_conn)
    with db_conn.cursor() as cur:
        cur.execute(
            "INSERT INTO clause_embeddings_openai_text_embedding_3_large "
            "(clause_id, embedding) VALUES (%s, %s)",
            (clause_id, _vector(first=1.0)),
        )


async def _stub_understand(query: str, turns: list) -> QueryIntent:
    return QueryIntent(intent="CURRENT_REQUIREMENT")


def _stub_generate_citing(clause_id: str, quoted_text: str):
    async def _generate(query: str, intent: QueryIntent, evidence: list) -> AnswerOutput:
        return AnswerOutput(
            answer="## Applicable Requirements\nSee the cited clause.",
            citations=[CitationRef(clause_id=clause_id, quoted_text=quoted_text)],
        )

    return _generate


@pytest.mark.asyncio
async def test_run_query_returns_insufficient_evidence_when_nothing_retrieved(
    db_conn, async_db_conn, async_neo4j_driver
):
    _seed_ready_index(db_conn)

    result = await run_query(
        async_db_conn,
        async_neo4j_driver,
        query="What are the requirements for something never ingested?",
        regulator=None,
        as_of_date=None,
        prior_turns=[],
        query_vector=_vector(first=1.0),
        embedding_model_id=EMBEDDING_MODEL_ID,
        understand=_stub_understand,
        generate=_stub_generate_citing("unused", "unused"),
    )

    assert result.answer == INSUFFICIENT_EVIDENCE_MESSAGE
    assert result.citations == []
    assert result.vector_candidate_count == 0


@pytest.mark.asyncio
async def test_run_query_returns_validated_citation_for_matched_clause(
    db_conn, async_db_conn, async_neo4j_driver
):
    _seed_ready_index(db_conn)
    _seed_clause(
        db_conn,
        clause_id="rbi:run-query-1:0",
        document_id="rbi:run-query-1",
        text="Entities must report incidents within 15 days.",
    )

    result = await run_query(
        async_db_conn,
        async_neo4j_driver,
        query="What is the incident reporting deadline?",
        regulator=None,
        as_of_date=None,
        prior_turns=[],
        query_vector=_vector(first=1.0),
        embedding_model_id=EMBEDDING_MODEL_ID,
        understand=_stub_understand,
        generate=_stub_generate_citing("rbi:run-query-1:0", "report incidents within 15 days"),
    )

    assert result.answer == "## Applicable Requirements\nSee the cited clause."
    assert len(result.citations) == 1
    assert result.citations[0].clause_id == "rbi:run-query-1:0"
    assert result.confidence.citation_coverage == 1.0
    assert result.applicable_documents[0].document_id == "rbi:run-query-1"


@pytest.mark.asyncio
async def test_run_query_falls_back_to_insufficient_evidence_when_citation_invalid(
    db_conn, async_db_conn, async_neo4j_driver
):
    _seed_ready_index(db_conn)
    _seed_clause(
        db_conn,
        clause_id="rbi:run-query-2:0",
        document_id="rbi:run-query-2",
        text="Entities must report incidents within 15 days.",
    )

    result = await run_query(
        async_db_conn,
        async_neo4j_driver,
        query="What is the incident reporting deadline?",
        regulator=None,
        as_of_date=None,
        prior_turns=[],
        query_vector=_vector(first=1.0),
        embedding_model_id=EMBEDDING_MODEL_ID,
        understand=_stub_understand,
        generate=_stub_generate_citing("rbi:run-query-2:0", "a quote that does not appear"),
    )

    assert result.answer == INSUFFICIENT_EVIDENCE_MESSAGE
    assert result.citations == []
