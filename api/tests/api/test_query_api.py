from datetime import UTC, datetime

import app.api.routes.query as query_module
import app.retrieval.query_embedding as query_embedding_module
from app.agents.answer_agent import AnswerOutput, CitationRef
from app.agents.query_agent import QueryIntent
from app.auth.csrf import CSRF_HEADER_NAME
from app.config import settings

EMBEDDING_MODEL_ID = "openai:text-embedding-3-large"


def _login(client, seed_user):
    seed_user(email="analyst@example.com", password="correct-horse-battery")
    client.post(
        "/v1/auth/login",
        json={"email": "analyst@example.com", "password": "correct-horse-battery"},
    )
    return {CSRF_HEADER_NAME: client.cookies[settings.csrf_cookie_name]}


def _vector(*, first: float = 1.0) -> list[float]:
    return [first, 0.0] + [0.0] * 1534


def _seed_ready_index(db_conn) -> None:
    db_conn.execute(
        "INSERT INTO embedding_models (embedding_model_id, provider, model_id, dimension, "
        "status, table_name, is_default) VALUES (%s, 'openai', 'text-embedding-3-large', 1536, "
        "'ready', 'clause_embeddings_openai_text_embedding_3_large', true)",
        (EMBEDDING_MODEL_ID,),
    )


def _seed_clause(db_conn, *, clause_id: str, document_id: str, text: str) -> None:
    from pgvector.psycopg import register_vector

    db_conn.execute(
        """
        INSERT INTO documents
            (document_id, regulator, document_type, title, source_url, source_checksum,
             retrieved_at, parser_version, ingestion_version)
        VALUES (%(document_id)s, 'RBI', 'circular', 'Doc', 'https://rbi.org.in/x.pdf', 'a',
                %(now)s, '1.0.0', '1.0.0')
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
            (clause_id, _vector()),
        )


def _use_fake_embedder(monkeypatch) -> None:
    monkeypatch.setattr(settings, "ingestion_embedding_provider", "openai")
    monkeypatch.setattr(settings, "ingestion_embedding_model_id", "text-embedding-3-large")
    monkeypatch.setattr(settings, "ingestion_embedding_api_key", "test-key")

    def _fake_embed_batch(texts, **kwargs):
        return [_vector() for _ in texts]

    monkeypatch.setattr(query_embedding_module, "embed_batch", _fake_embed_batch)


def _use_fake_agents(monkeypatch, *, clause_id: str, quoted_text: str) -> None:
    # Substitutes the two seams CODING_STANDARDS.md marks as never mocked to
    # assert an Agent "worked" (understand_query/generate_answer themselves)
    # plus the model factory, which needs a real provider SDK extra this
    # test environment does not install. Everything else in the request -
    # credential resolution, retrieval, reranking, citation validation,
    # conversation persistence, telemetry - runs for real. This test proves
    # the route's wiring, not answer quality (that belongs to the
    # evaluation suite, PRD §53-60, not here).
    monkeypatch.setattr(query_module, "build_model", lambda **kwargs: object())

    async def _fake_understand(model, query, prior_turns):
        return QueryIntent(intent="CURRENT_REQUIREMENT")

    async def _fake_generate(model, query, intent, evidence):
        return AnswerOutput(
            answer="## Applicable Requirements\nSee the cited clause.",
            citations=[CitationRef(clause_id=clause_id, quoted_text=quoted_text)],
        )

    monkeypatch.setattr(query_module, "understand_query", _fake_understand)
    monkeypatch.setattr(query_module, "generate_answer", _fake_generate)


def _configure_credential(client, headers) -> None:
    client.post(
        "/v1/credentials",
        json={"provider": "anthropic", "model_id": "claude-sonnet-4-5", "api_key": "sk-ant-test"},
        headers=headers,
    )


def test_query_requires_auth(client):
    resp = client.post("/v1/query", json={"query": "What are the KYC requirements?"})
    assert resp.status_code == 401


def test_query_without_model_returns_model_required_error(client, seed_user):
    headers = _login(client, seed_user)

    resp = client.post(
        "/v1/query", json={"query": "What are the KYC requirements?"}, headers=headers
    )

    assert resp.status_code == 400
    assert resp.json()["detail"]["error"] == "model_required"


def test_query_with_unsupported_provider_returns_400(client, seed_user):
    headers = _login(client, seed_user)

    resp = client.post(
        "/v1/query",
        json={
            "query": "What are the KYC requirements?",
            "model": {"provider": "cohere", "model_id": "command-r"},
        },
        headers=headers,
    )

    assert resp.status_code == 400


def test_query_without_configured_credential_returns_424(client, seed_user):
    headers = _login(client, seed_user)

    resp = client.post(
        "/v1/query",
        json={
            "query": "What are the KYC requirements?",
            "model": {"provider": "anthropic", "model_id": "claude-sonnet-4-5"},
        },
        headers=headers,
    )

    assert resp.status_code == 424


def test_query_with_unknown_conversation_id_returns_404(client, seed_user):
    headers = _login(client, seed_user)
    _configure_credential(client, headers)

    resp = client.post(
        "/v1/query",
        json={
            "query": "Follow-up question",
            "model": {"provider": "anthropic", "model_id": "claude-sonnet-4-5"},
            "conversation_id": "00000000-0000-0000-0000-000000000000",
        },
        headers=headers,
    )

    assert resp.status_code == 404


def test_query_returns_validated_answer_and_persists_conversation(
    client, seed_user, db_conn, monkeypatch
):
    headers = _login(client, seed_user)
    _configure_credential(client, headers)
    _seed_ready_index(db_conn)
    _seed_clause(
        db_conn,
        clause_id="rbi:query-api-1:0",
        document_id="rbi:query-api-1",
        text="Entities must report incidents within 15 days.",
    )
    _use_fake_embedder(monkeypatch)
    _use_fake_agents(
        monkeypatch, clause_id="rbi:query-api-1:0", quoted_text="report incidents within 15 days"
    )

    resp = client.post(
        "/v1/query",
        json={
            "query": "What is the incident reporting deadline?",
            "model": {"provider": "anthropic", "model_id": "claude-sonnet-4-5"},
        },
        headers=headers,
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["answer"] == "## Applicable Requirements\nSee the cited clause."
    assert body["citations"][0]["clause_id"] == "rbi:query-api-1:0"
    assert body["confidence"]["citation_coverage"] == 1.0
    conversation_id = body["conversation_id"]
    assert conversation_id

    turn_row = db_conn.execute(
        "SELECT question, answer FROM conversation_turns WHERE conversation_id = %s",
        (conversation_id,),
    ).fetchone()
    assert turn_row == ("What is the incident reporting deadline?", body["answer"])

    telemetry_row = db_conn.execute(
        "SELECT model_provider, model_id, vector_candidates FROM query_telemetry"
    ).fetchone()
    assert telemetry_row == ("anthropic", "claude-sonnet-4-5", 1)


def test_query_follow_up_reuses_conversation_and_appends_turn(
    client, seed_user, db_conn, monkeypatch
):
    headers = _login(client, seed_user)
    _configure_credential(client, headers)
    _seed_ready_index(db_conn)
    _seed_clause(
        db_conn,
        clause_id="rbi:query-api-2:0",
        document_id="rbi:query-api-2",
        text="Entities must report incidents within 15 days.",
    )
    _use_fake_embedder(monkeypatch)
    _use_fake_agents(
        monkeypatch, clause_id="rbi:query-api-2:0", quoted_text="report incidents within 15 days"
    )

    first = client.post(
        "/v1/query",
        json={
            "query": "What is the incident reporting deadline?",
            "model": {"provider": "anthropic", "model_id": "claude-sonnet-4-5"},
        },
        headers=headers,
    )
    conversation_id = first.json()["conversation_id"]

    second = client.post(
        "/v1/query",
        json={
            "query": "What about a follow-up?",
            "model": {"provider": "anthropic", "model_id": "claude-sonnet-4-5"},
            "conversation_id": conversation_id,
        },
        headers=headers,
    )

    assert second.status_code == 200
    assert second.json()["conversation_id"] == conversation_id

    turn_rows = db_conn.execute(
        "SELECT turn_index, question FROM conversation_turns WHERE conversation_id = %s "
        "ORDER BY turn_index",
        (conversation_id,),
    ).fetchall()
    assert [r[0] for r in turn_rows] == [0, 1]
    assert turn_rows[1][1] == "What about a follow-up?"
