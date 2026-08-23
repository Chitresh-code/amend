from datetime import UTC, datetime

from app.auth.csrf import CSRF_HEADER_NAME
from app.config import settings


def _login(client, seed_user):
    seed_user(email="analyst@example.com", password="correct-horse-battery")
    client.post(
        "/v1/auth/login",
        json={"email": "analyst@example.com", "password": "correct-horse-battery"},
    )
    return {CSRF_HEADER_NAME: client.cookies[settings.csrf_cookie_name]}


def _seed_clauses(db_conn) -> None:
    db_conn.execute(
        """
        INSERT INTO documents
            (document_id, regulator, document_type, title, reference_number,
             publication_date, source_url, source_checksum, retrieved_at,
             parser_version, ingestion_version)
        VALUES
            ('rbi:clause-doc-1', 'RBI', 'master_direction', 'RBI doc', 'RBI/2023-24/1',
             '2023-04-01', 'https://rbi.org.in/x.pdf', 'a', %(now)s, '1.0.0', '1.0.0')
        """,
        {"now": datetime.now(UTC)},
    )
    db_conn.execute(
        "INSERT INTO clauses (clause_id, clause_number, heading, text, document_id, "
        "page_number) VALUES "
        "('rbi:clause-doc-1:0000', '5', 'Application', "
        "'submit an online application in terms of para 5.1 of this circular', "
        "'rbi:clause-doc-1', 3), "
        "('rbi:clause-doc-1:0001', '5.1', 'Requirements', 'requirement text', "
        "'rbi:clause-doc-1', 3)"
    )


def _seed_references(neo4j_driver) -> None:
    with neo4j_driver.session() as session:
        session.run(
            "MERGE (a:Clause {clause_id: 'rbi:clause-doc-1:0000'}) "
            "SET a.document_id = 'rbi:clause-doc-1', a.clause_number = '5' "
            "MERGE (b:Clause {clause_id: 'rbi:clause-doc-1:0001'}) "
            "SET b.document_id = 'rbi:clause-doc-1', b.clause_number = '5.1' "
            "MERGE (a)-[rel:REFERENCES]->(b) "
            "SET rel.confidence = 0.7, rel.extraction_method = 'explicit_reference', "
            "    rel.review_status = 'automatic'"
        )


def _seed_supersession(neo4j_driver) -> None:
    with neo4j_driver.session() as session:
        session.run(
            "MERGE (old:Document {document_id: 'rbi:clause-doc-1'}) SET old.title = 'RBI doc' "
            "MERGE (new:Document {document_id: 'rbi:clause-doc-2'}) "
            "SET new.title = 'RBI newer doc' "
            "MERGE (new)-[r:SUPERSEDES]->(old) "
            "SET r.confidence = 0.9, r.extraction_method = 'explicit_reference', "
            "    r.review_status = 'automatic'"
        )


def test_get_clause_requires_auth(client):
    resp = client.get("/v1/clauses/rbi:clause-doc-1:0000")
    assert resp.status_code == 401


def test_get_clause_returns_404_for_unknown_clause(client, seed_user):
    headers = _login(client, seed_user)
    resp = client.get("/v1/clauses/does-not-exist", headers=headers)
    assert resp.status_code == 404


def test_get_clause_returns_document_metadata_and_text(client, seed_user, db_conn):
    headers = _login(client, seed_user)
    _seed_clauses(db_conn)

    resp = client.get("/v1/clauses/rbi:clause-doc-1:0001", headers=headers)

    assert resp.status_code == 200
    body = resp.json()
    assert body["clause_id"] == "rbi:clause-doc-1:0001"
    assert body["document_id"] == "rbi:clause-doc-1"
    assert body["document_title"] == "RBI doc"
    assert body["regulator"] == "RBI"
    assert body["reference_number"] == "RBI/2023-24/1"
    assert body["clause_number"] == "5.1"
    assert body["clause_text"] == "requirement text"
    assert body["status"] == "active"
    assert body["superseded_by"] == []
    assert body["references"] == []


def test_get_clause_lists_references_in_both_directions(client, seed_user, db_conn, neo4j_driver):
    headers = _login(client, seed_user)
    _seed_clauses(db_conn)
    _seed_references(neo4j_driver)

    outgoing = client.get("/v1/clauses/rbi:clause-doc-1:0000", headers=headers)
    incoming = client.get("/v1/clauses/rbi:clause-doc-1:0001", headers=headers)

    assert outgoing.status_code == 200
    assert outgoing.json()["references"] == [
        {
            "direction": "outgoing",
            "related_clause_id": "rbi:clause-doc-1:0001",
            "related_clause_number": "5.1",
            "confidence": 0.7,
        }
    ]

    assert incoming.status_code == 200
    assert incoming.json()["references"] == [
        {
            "direction": "incoming",
            "related_clause_id": "rbi:clause-doc-1:0000",
            "related_clause_number": "5",
            "confidence": 0.7,
        }
    ]


def test_get_clause_lineage_requires_auth(client):
    resp = client.get("/v1/clauses/rbi:clause-doc-1:0000/lineage")
    assert resp.status_code == 401


def test_get_clause_lineage_returns_404_for_unknown_clause(client, seed_user):
    headers = _login(client, seed_user)
    resp = client.get("/v1/clauses/does-not-exist/lineage", headers=headers)
    assert resp.status_code == 404


def test_get_clause_lineage_resolves_containing_documents_chain(
    client, seed_user, db_conn, neo4j_driver
):
    headers = _login(client, seed_user)
    _seed_clauses(db_conn)
    with neo4j_driver.session() as session:
        session.run(
            "MERGE (r:Regulator {name: 'RBI'}) "
            "MERGE (old:Document {document_id: 'rbi:clause-doc-1'}) "
            "SET old.title = 'RBI doc', old.document_type = 'master_direction', "
            "    old.reference_number = 'RBI/2023-24/1' "
            "MERGE (new:Document {document_id: 'rbi:clause-doc-2'}) "
            "SET new.title = 'RBI newer doc', new.document_type = 'master_direction', "
            "    new.reference_number = 'RBI/2024-25/1' "
            "MERGE (r)-[:ISSUES]->(old) "
            "MERGE (r)-[:ISSUES]->(new) "
            "MERGE (new)-[rel:SUPERSEDES]->(old) SET rel.confidence = 0.9"
        )

    resp = client.get("/v1/clauses/rbi:clause-doc-1:0000/lineage", headers=headers)

    assert resp.status_code == 200
    body = resp.json()
    assert {n["document_id"] for n in body["nodes"]} == {"rbi:clause-doc-1", "rbi:clause-doc-2"}
    assert body["edges"] == [
        {
            "source_document_id": "rbi:clause-doc-2",
            "target_document_id": "rbi:clause-doc-1",
            "relationship_type": "SUPERSEDES",
            "confidence": 0.9,
        }
    ]


def test_get_clause_marks_status_superseded_when_document_superseded(
    client, seed_user, db_conn, neo4j_driver
):
    headers = _login(client, seed_user)
    _seed_clauses(db_conn)
    _seed_supersession(neo4j_driver)

    resp = client.get("/v1/clauses/rbi:clause-doc-1:0000", headers=headers)

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "superseded"
    assert body["superseded_by"] == [
        {
            "relationship_type": "SUPERSEDES",
            "related_document_id": "rbi:clause-doc-2",
            "related_document_title": "RBI newer doc",
            "confidence": 0.9,
        }
    ]
