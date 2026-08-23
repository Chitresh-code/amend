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


def _seed_document(db_conn) -> None:
    db_conn.execute(
        """
        INSERT INTO documents
            (document_id, regulator, document_type, title, reference_number,
             publication_date, source_url, source_checksum, retrieved_at,
             parser_version, ingestion_version)
        VALUES
            ('rbi:doc-1', 'RBI', 'master_direction', 'RBI doc', 'RBI/2023-24/1',
             '2023-04-01', 'https://rbi.org.in/x.pdf', 'a', %(now)s, '1.0.0', '1.0.0')
        """,
        {"now": datetime.now(UTC)},
    )
    db_conn.execute(
        "INSERT INTO clauses (clause_id, parent_clause_id, clause_number, heading, text, "
        "document_id, page_number) VALUES "
        "('rbi:doc-1:0000', NULL, '4', 'Outsourcing', 'top level text', 'rbi:doc-1', 1), "
        "('rbi:doc-1:0001', 'rbi:doc-1:0000', '4.2', 'Sub-clause', 'nested text', 'rbi:doc-1', 1)"
    )


def _seed_supersession(neo4j_driver) -> None:
    with neo4j_driver.session() as session:
        session.run(
            "MERGE (old:Document {document_id: 'rbi:doc-1'}) SET old.title = 'RBI doc' "
            "MERGE (new:Document {document_id: 'rbi:doc-2'}) SET new.title = 'RBI newer doc' "
            "MERGE (new)-[r:SUPERSEDES]->(old) "
            "SET r.confidence = 0.9, r.extraction_method = 'explicit_reference', "
            "    r.review_status = 'automatic'"
        )


def test_get_document_requires_auth(client):
    resp = client.get("/v1/documents/rbi:doc-1")
    assert resp.status_code == 401


def test_get_document_returns_404_for_unknown_document(client, seed_user):
    headers = _login(client, seed_user)
    resp = client.get("/v1/documents/does-not-exist", headers=headers)
    assert resp.status_code == 404


def test_get_document_returns_metadata_and_nested_clause_hierarchy(client, seed_user, db_conn):
    headers = _login(client, seed_user)
    _seed_document(db_conn)

    resp = client.get("/v1/documents/rbi:doc-1", headers=headers)

    assert resp.status_code == 200
    body = resp.json()
    assert body["document_id"] == "rbi:doc-1"
    assert body["regulator"] == "RBI"
    assert body["reference_number"] == "RBI/2023-24/1"
    assert body["status"] == "active"
    assert body["superseded_by"] == []
    assert len(body["clauses"]) == 1
    root = body["clauses"][0]
    assert root["clause_id"] == "rbi:doc-1:0000"
    assert [c["clause_id"] for c in root["children"]] == ["rbi:doc-1:0001"]


def test_get_document_marks_status_superseded(client, seed_user, db_conn, neo4j_driver):
    headers = _login(client, seed_user)
    _seed_document(db_conn)
    _seed_supersession(neo4j_driver)

    resp = client.get("/v1/documents/rbi:doc-1", headers=headers)

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "superseded"
    assert body["superseded_by"] == [
        {
            "relationship_type": "SUPERSEDES",
            "related_document_id": "rbi:doc-2",
            "related_document_title": "RBI newer doc",
            "confidence": 0.9,
        }
    ]


def _seed_lineage_chain(db_conn, neo4j_driver) -> None:
    db_conn.execute(
        """
        INSERT INTO documents
            (document_id, regulator, document_type, title, reference_number,
             publication_date, source_url, source_checksum, retrieved_at,
             parser_version, ingestion_version)
        VALUES
            ('rbi:lineage-a', 'RBI', 'circular', 'Original circular', 'RBI/A',
             '2015-01-01', 'https://rbi.org.in/a.pdf', 'a', %(now)s, '1.0.0', '1.0.0'),
            ('rbi:lineage-b', 'RBI', 'circular', 'Amending circular', 'RBI/B',
             '2020-01-01', 'https://rbi.org.in/b.pdf', 'b', %(now)s, '1.0.0', '1.0.0'),
            ('rbi:lineage-c', 'RBI', 'master_direction', 'Current consolidated publication',
             'RBI/C', '2023-01-01', 'https://rbi.org.in/c.pdf', 'c', %(now)s, '1.0.0', '1.0.0')
        """,
        {"now": datetime.now(UTC)},
    )
    with neo4j_driver.session() as session:
        session.run(
            "MERGE (r:Regulator {name: 'RBI'}) "
            "MERGE (a:Document {document_id: 'rbi:lineage-a'}) "
            "SET a.title = 'Original circular', a.document_type = 'circular', "
            "    a.reference_number = 'RBI/A' "
            "MERGE (b:Document {document_id: 'rbi:lineage-b'}) "
            "SET b.title = 'Amending circular', b.document_type = 'circular', "
            "    b.reference_number = 'RBI/B' "
            "MERGE (c:Document {document_id: 'rbi:lineage-c'}) "
            "SET c.title = 'Current consolidated publication', "
            "    c.document_type = 'master_direction', c.reference_number = 'RBI/C' "
            "MERGE (r)-[:ISSUES]->(a) "
            "MERGE (r)-[:ISSUES]->(b) "
            "MERGE (r)-[:ISSUES]->(c) "
            "MERGE (b)-[rb:SUPERSEDES]->(a) SET rb.confidence = 0.9 "
            "MERGE (c)-[rc:SUPERSEDES]->(b) SET rc.confidence = 0.85"
        )


def test_get_document_lineage_requires_auth(client):
    resp = client.get("/v1/documents/rbi:lineage-a/lineage")
    assert resp.status_code == 401


def test_get_document_lineage_returns_404_for_unknown_document(client, seed_user):
    headers = _login(client, seed_user)
    resp = client.get("/v1/documents/does-not-exist/lineage", headers=headers)
    assert resp.status_code == 404


def test_get_document_lineage_returns_full_chain_from_any_member(
    client, seed_user, db_conn, neo4j_driver
):
    headers = _login(client, seed_user)
    _seed_lineage_chain(db_conn, neo4j_driver)

    resp = client.get("/v1/documents/rbi:lineage-a/lineage", headers=headers)

    assert resp.status_code == 200
    body = resp.json()
    assert {n["document_id"] for n in body["nodes"]} == {
        "rbi:lineage-a",
        "rbi:lineage-b",
        "rbi:lineage-c",
    }
    status_by_id = {n["document_id"]: n["status"] for n in body["nodes"]}
    assert status_by_id == {
        "rbi:lineage-a": "superseded",
        "rbi:lineage-b": "superseded",
        "rbi:lineage-c": "active",
    }
    edge_pairs = {
        (e["source_document_id"], e["target_document_id"], e["relationship_type"])
        for e in body["edges"]
    }
    assert edge_pairs == {
        ("rbi:lineage-b", "rbi:lineage-a", "SUPERSEDES"),
        ("rbi:lineage-c", "rbi:lineage-b", "SUPERSEDES"),
    }


def test_get_document_lineage_returns_single_node_when_isolated(
    client, seed_user, db_conn, neo4j_driver
):
    headers = _login(client, seed_user)
    _seed_document(db_conn)
    with neo4j_driver.session() as session:
        session.run(
            "MERGE (r:Regulator {name: 'RBI'}) "
            "MERGE (d:Document {document_id: 'rbi:doc-1'}) "
            "SET d.title = 'RBI doc', d.document_type = 'master_direction', "
            "    d.reference_number = 'RBI/2023-24/1' "
            "MERGE (r)-[:ISSUES]->(d)"
        )

    resp = client.get("/v1/documents/rbi:doc-1/lineage", headers=headers)

    assert resp.status_code == 200
    body = resp.json()
    assert [n["document_id"] for n in body["nodes"]] == ["rbi:doc-1"]
    assert body["nodes"][0]["status"] == "active"
    assert body["edges"] == []
