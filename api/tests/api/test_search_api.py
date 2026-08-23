from datetime import UTC, datetime

from pgvector.psycopg import register_vector

import app.retrieval.query_embedding as query_embedding_module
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


def _seed_graph(neo4j_driver) -> None:
    with neo4j_driver.session() as session:
        session.run(
            "MERGE (d1:Document {document_id: 'rbi:search-1'}) SET d1.title = 'RBI doc' "
            "MERGE (d2:Document {document_id: 'rbi:search-2'}) SET d2.title = 'RBI newer doc' "
            "MERGE (d1)-[r:AMENDS]->(d2) "
            "SET r.confidence = 0.85, r.extraction_method = 'explicit_reference', "
            "    r.review_status = 'automatic'"
        )
        session.run(
            "MERGE (a:Clause {clause_id: 'rbi:search-1:0'}) "
            "SET a.document_id = 'rbi:search-1', a.clause_number = '1', a.heading = 'Close match', "
            "    a.text = 'closest text' "
            "MERGE (b:Clause {clause_id: 'rbi:search-1:1'}) "
            "SET b.document_id = 'rbi:search-1', b.clause_number = '2', b.heading = 'Far match', "
            "    b.text = 'far text' "
            "MERGE (a)-[rel:REFERENCES]->(b) "
            "SET rel.confidence = 0.7, rel.extraction_method = 'explicit_reference', "
            "    rel.review_status = 'automatic'"
        )


def _seed_temporal_clauses(db_conn) -> None:
    db_conn.execute(
        """
        INSERT INTO documents
            (document_id, regulator, document_type, title, publication_date, source_url,
             source_checksum, retrieved_at, parser_version, ingestion_version)
        VALUES
            ('rbi:search-temp-1', 'RBI', 'master_direction', 'RBI dated doc', '2020-01-01',
             'https://rbi.org.in/temp.pdf', 'c', %(now)s, '1.0.0', '1.0.0')
        """,
        {"now": datetime.now(UTC)},
    )
    db_conn.execute(
        """
        INSERT INTO clauses (clause_id, document_id, clause_number, heading, text,
                              effective_from)
        VALUES
            ('rbi:search-temp-1:0', 'rbi:search-temp-1', '1', 'Later provision',
             'took effect later', '2022-01-01')
        """
    )

    register_vector(db_conn)
    with db_conn.cursor() as cur:
        cur.execute(
            "INSERT INTO clause_embeddings_openai_text_embedding_3_large "
            "(clause_id, embedding) VALUES (%s, %s)",
            ("rbi:search-temp-1:0", _vector(first=1.0)),
        )


def _seed_supersession(neo4j_driver) -> None:
    with neo4j_driver.session() as session:
        session.run(
            "MERGE (old:Document {document_id: 'rbi:search-1'}) SET old.title = 'RBI doc' "
            "MERGE (new:Document {document_id: 'rbi:search-3'}) SET new.title = 'RBI newest doc' "
            "MERGE (new)-[r:SUPERSEDES]->(old) "
            "SET r.confidence = 0.9, r.extraction_method = 'explicit_reference', "
            "    r.review_status = 'automatic'"
        )


def _use_fake_embedder(monkeypatch, vector: list[float]) -> None:
    monkeypatch.setattr(settings, "ingestion_embedding_provider", "openai")
    monkeypatch.setattr(settings, "ingestion_embedding_model_id", "text-embedding-3-large")
    monkeypatch.setattr(settings, "ingestion_embedding_api_key", "test-key")

    def _fake_embed_batch(texts, **kwargs):
        return [vector for _ in texts]

    monkeypatch.setattr(query_embedding_module, "embed_batch", _fake_embed_batch)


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

    monkeypatch.setattr(query_embedding_module, "embed_batch", _raise)

    resp = client.post("/v1/search", json={"query": "requirements"}, headers=headers)

    assert resp.status_code == 502


def test_search_rejects_empty_query(client, seed_user):
    headers = _login(client, seed_user)
    resp = client.post("/v1/search", json={"query": ""}, headers=headers)
    assert resp.status_code == 422


def test_search_with_as_of_date_excludes_clauses_not_yet_effective(
    client, seed_user, db_conn, monkeypatch
):
    headers = _login(client, seed_user)
    _seed_ready_index(db_conn)
    _seed_temporal_clauses(db_conn)
    _use_fake_embedder(monkeypatch, _vector(first=1.0))

    too_early = client.post(
        "/v1/search",
        json={"query": "requirements", "as_of_date": "2021-01-01"},
        headers=headers,
    )
    after_effective = client.post(
        "/v1/search",
        json={"query": "requirements", "as_of_date": "2022-06-01"},
        headers=headers,
    )

    assert too_early.status_code == 200
    assert too_early.json()["results"] == []
    assert after_effective.status_code == 200
    assert [r["clause_id"] for r in after_effective.json()["results"]] == ["rbi:search-temp-1:0"]


def test_search_without_expand_graph_returns_no_document_relationships(
    client, seed_user, db_conn, monkeypatch
):
    headers = _login(client, seed_user)
    _seed_ready_index(db_conn)
    _seed_clauses(db_conn)
    _use_fake_embedder(monkeypatch, _vector(first=1.0))

    resp = client.post("/v1/search", json={"query": "requirements"}, headers=headers)

    assert resp.status_code == 200
    assert resp.json()["document_relationships"] == []
    assert all(r["source"] == "vector" for r in resp.json()["results"])


def test_search_with_expand_graph_includes_referenced_clauses_and_document_relationships(
    client, seed_user, db_conn, neo4j_driver, monkeypatch
):
    headers = _login(client, seed_user)
    _seed_ready_index(db_conn)
    _seed_clauses(db_conn)
    _seed_graph(neo4j_driver)
    _use_fake_embedder(monkeypatch, _vector(first=1.0))

    resp = client.post(
        "/v1/search",
        json={"query": "requirements", "top_k": 1, "regulator": "RBI", "expand_graph": True},
        headers=headers,
    )

    assert resp.status_code == 200
    body = resp.json()

    assert [r["clause_id"] for r in body["results"]] == ["rbi:search-1:0", "rbi:search-1:1"]
    assert body["results"][0]["source"] == "vector"
    graph_result = body["results"][1]
    assert graph_result["source"] == "graph_reference"
    assert graph_result["referenced_from"] == "rbi:search-1:0"
    assert graph_result["score"] == 0.7

    assert body["document_relationships"] == [
        {
            "document_id": "rbi:search-1",
            "relationship_type": "AMENDS",
            "direction": "outgoing",
            "related_document_id": "rbi:search-2",
            "related_document_title": "RBI newer doc",
            "confidence": 0.85,
        }
    ]


def test_search_without_resolve_supersession_leaves_superseded_by_empty(
    client, seed_user, db_conn, neo4j_driver, monkeypatch
):
    headers = _login(client, seed_user)
    _seed_ready_index(db_conn)
    _seed_clauses(db_conn)
    _seed_supersession(neo4j_driver)
    _use_fake_embedder(monkeypatch, _vector(first=1.0))

    resp = client.post("/v1/search", json={"query": "requirements"}, headers=headers)

    assert resp.status_code == 200
    assert all(r["superseded_by"] == [] for r in resp.json()["results"])


def test_search_with_resolve_supersession_flags_superseded_document(
    client, seed_user, db_conn, neo4j_driver, monkeypatch
):
    headers = _login(client, seed_user)
    _seed_ready_index(db_conn)
    _seed_clauses(db_conn)
    _seed_supersession(neo4j_driver)
    _use_fake_embedder(monkeypatch, _vector(first=1.0))

    resp = client.post(
        "/v1/search",
        json={"query": "requirements", "resolve_supersession": True},
        headers=headers,
    )

    assert resp.status_code == 200
    results = {r["clause_id"]: r for r in resp.json()["results"]}
    assert results["rbi:search-1:0"]["superseded_by"] == [
        {
            "relationship_type": "SUPERSEDES",
            "related_document_id": "rbi:search-3",
            "related_document_title": "RBI newest doc",
            "confidence": 0.9,
        }
    ]
    assert results["rbi:search-1:1"]["superseded_by"] == results["rbi:search-1:0"]["superseded_by"]
    assert results["sebi:search-1:0"]["superseded_by"] == []
