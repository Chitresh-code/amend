from datetime import UTC, datetime

from pgvector.psycopg import register_vector

import app.api.routes.search as search_module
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


def _vector(*, first: float, second: float = 0.0) -> list[float]:
    return [first, second] + [0.0] * 1534


def _seed_ready_index(db_conn, *, is_default: bool = True) -> None:
    db_conn.execute(
        "INSERT INTO embedding_models (embedding_model_id, provider, model_id, dimension, "
        "status, table_name, is_default) VALUES (%s, 'openai', 'text-embedding-3-large', 1536, "
        "'ready', 'clause_embeddings_openai_text_embedding_3_large', %s)",
        (EMBEDDING_MODEL_ID, is_default),
    )


def _seed_clauses(db_conn) -> None:
    db_conn.execute(
        """
        INSERT INTO documents
            (document_id, regulator, document_type, title, source_url, source_checksum,
             retrieved_at, parser_version, ingestion_version)
        VALUES
            ('rbi:search-1', 'RBI', 'master_direction', 'RBI doc', 'https://rbi.org.in/x.pdf',
             'a', %(now)s, '1.0.0', '1.0.0'),
            ('sebi:search-1', 'SEBI', 'master_circular', 'SEBI doc', 'https://sebi.gov.in/x.pdf',
             'b', %(now)s, '1.0.0', '1.0.0')
        """,
        {"now": datetime.now(UTC)},
    )
    db_conn.execute(
        "INSERT INTO clauses (clause_id, document_id, clause_number, heading, text) VALUES "
        "('rbi:search-1:0', 'rbi:search-1', '1', 'Close match', 'closest text'), "
        "('rbi:search-1:1', 'rbi:search-1', '2', 'Far match', 'far text'), "
        "('sebi:search-1:0', 'sebi:search-1', '1', 'SEBI match', 'sebi text')"
    )

    register_vector(db_conn)
    with db_conn.cursor() as cur:
        cur.execute(
            "INSERT INTO clause_embeddings_openai_text_embedding_3_large "
            "(clause_id, embedding) VALUES (%s, %s), (%s, %s), (%s, %s)",
            (
                "rbi:search-1:0",
                _vector(first=1.0),
                "rbi:search-1:1",
                _vector(first=-1.0),
                "sebi:search-1:0",
                _vector(first=0.9, second=0.2),
            ),
        )


def _use_fake_embedder(monkeypatch, vector: list[float]) -> None:
    monkeypatch.setattr(settings, "ingestion_embedding_provider", "openai")
    monkeypatch.setattr(settings, "ingestion_embedding_model_id", "text-embedding-3-large")
    monkeypatch.setattr(settings, "ingestion_embedding_api_key", "test-key")

    def _fake_embed_batch(texts, **kwargs):
        return [vector for _ in texts]

    monkeypatch.setattr(search_module, "embed_batch", _fake_embed_batch)


def test_search_requires_auth(client):
    resp = client.post("/v1/search", json={"query": "IT outsourcing requirements"})
    assert resp.status_code == 401


def test_search_ranks_and_filters_results(client, seed_user, db_conn, monkeypatch):
    headers = _login(client, seed_user)
    _seed_ready_index(db_conn)
    _seed_clauses(db_conn)
    _use_fake_embedder(monkeypatch, _vector(first=1.0))

    resp = client.post("/v1/search", json={"query": "IT outsourcing requirements"}, headers=headers)

    assert resp.status_code == 200
    body = resp.json()
    assert body["embedding_model_id"] == EMBEDDING_MODEL_ID
    assert [r["clause_id"] for r in body["results"]] == [
        "rbi:search-1:0",
        "sebi:search-1:0",
        "rbi:search-1:1",
    ]
    assert body["results"][0]["score"] < body["results"][1]["score"]


def test_search_filters_by_regulator(client, seed_user, db_conn, monkeypatch):
    headers = _login(client, seed_user)
    _seed_ready_index(db_conn)
    _seed_clauses(db_conn)
    _use_fake_embedder(monkeypatch, _vector(first=1.0))

    resp = client.post(
        "/v1/search",
        json={"query": "requirements", "regulator": "SEBI"},
        headers=headers,
    )

    assert resp.status_code == 200
    results = resp.json()["results"]
    assert [r["clause_id"] for r in results] == ["sebi:search-1:0"]


def test_search_accepts_explicit_embedding_model_id(client, seed_user, db_conn, monkeypatch):
    headers = _login(client, seed_user)
    _seed_ready_index(db_conn, is_default=False)
    _seed_clauses(db_conn)
    _use_fake_embedder(monkeypatch, _vector(first=1.0))

    resp = client.post(
        "/v1/search",
        json={"query": "requirements", "embedding_model_id": EMBEDDING_MODEL_ID},
        headers=headers,
    )

    assert resp.status_code == 200
    assert resp.json()["embedding_model_id"] == EMBEDDING_MODEL_ID


def test_search_without_default_index_returns_503(client, seed_user, db_conn, monkeypatch):
    headers = _login(client, seed_user)
    _use_fake_embedder(monkeypatch, _vector(first=1.0))

    resp = client.post("/v1/search", json={"query": "requirements"}, headers=headers)

    assert resp.status_code == 503


def test_search_unknown_embedding_model_id_returns_404(client, seed_user, db_conn, monkeypatch):
    headers = _login(client, seed_user)
    _use_fake_embedder(monkeypatch, _vector(first=1.0))

    resp = client.post(
        "/v1/search",
        json={"query": "requirements", "embedding_model_id": "unknown:model"},
        headers=headers,
    )

    assert resp.status_code == 404


def test_search_non_ready_index_returns_400(client, seed_user, db_conn, monkeypatch):
    headers = _login(client, seed_user)
    db_conn.execute(
        "INSERT INTO embedding_models (embedding_model_id, provider, model_id, dimension, "
        "status) VALUES ('voyage:voyage-law-2', 'voyage', 'voyage-law-2', 1024, 'registered')"
    )
    _use_fake_embedder(monkeypatch, _vector(first=1.0))

    resp = client.post(
        "/v1/search",
        json={"query": "requirements", "embedding_model_id": "voyage:voyage-law-2"},
        headers=headers,
    )

    assert resp.status_code == 400


def test_search_without_matching_deployment_credentials_returns_503(
    client, seed_user, db_conn, monkeypatch
):
    headers = _login(client, seed_user)
    _seed_ready_index(db_conn)
    # settings.ingestion_embedding_provider/model_id left at their defaults
    # (empty strings), which don't match the seeded 'openai' index.

    resp = client.post("/v1/search", json={"query": "requirements"}, headers=headers)

    assert resp.status_code == 503


def test_search_embedding_provider_failure_returns_502(client, seed_user, db_conn, monkeypatch):
    from app.ingestion.embeddings import EmbeddingError

    headers = _login(client, seed_user)
    _seed_ready_index(db_conn)
    monkeypatch.setattr(settings, "ingestion_embedding_provider", "openai")
    monkeypatch.setattr(settings, "ingestion_embedding_model_id", "text-embedding-3-large")
    monkeypatch.setattr(settings, "ingestion_embedding_api_key", "test-key")

    def _raise(texts, **kwargs):
        raise EmbeddingError("upstream failure")

    monkeypatch.setattr(search_module, "embed_batch", _raise)

    resp = client.post("/v1/search", json={"query": "requirements"}, headers=headers)

    assert resp.status_code == 502


def test_search_rejects_empty_query(client, seed_user):
    headers = _login(client, seed_user)
    resp = client.post("/v1/search", json={"query": ""}, headers=headers)
    assert resp.status_code == 422
