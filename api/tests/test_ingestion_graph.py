from datetime import date

from app.ingestion.clauses import ClauseRecord
from app.ingestion.graph_writer import (
    DocumentRelationship,
    write_document_graph,
    write_document_relationship,
    write_document_relationships,
)
from app.ingestion.references import ClauseReference


def _write(
    driver,
    document_id: str,
    clauses: list[ClauseRecord],
    *,
    regulator: str = "RBI",
    clause_references: list[ClauseReference] | None = None,
):
    write_document_graph(
        driver,
        document_id=document_id,
        regulator=regulator,
        document_type="master_direction",
        title="Test document",
        reference_number=None,
        publication_date=date(2024, 1, 15),
        source_url="https://rbidocs.rbi.org.in/rdocs/notification/PDFs/test.PDF",
        checksum="deadbeef",
        clauses=clauses,
        clause_references=clause_references or [],
    )


def test_write_document_graph_creates_nodes_and_relationships(neo4j_driver):
    clauses = [
        ClauseRecord(
            clause_id="rbi:test-1#0", clause_number="1", heading="Scope", text="...", page_number=1
        ),
        ClauseRecord(
            clause_id="rbi:test-1#1",
            clause_number="2",
            heading="Applicability",
            text="...",
            page_number=2,
        ),
    ]
    _write(neo4j_driver, "rbi:test-1", clauses)

    with neo4j_driver.session() as session:
        doc = session.run(
            "MATCH (r:Regulator {name: 'RBI'})-[:ISSUES]->(d:Document {document_id: $id}) "
            "RETURN d.title AS title, d.status AS status",
            id="rbi:test-1",
        ).single()
        assert doc is not None
        assert doc["title"] == "Test document"
        assert doc["status"] == "active"

        clause_count = session.run(
            "MATCH (:Document {document_id: $id})-[:CONTAINS]->(c:Clause) RETURN count(c) AS n",
            id="rbi:test-1",
        ).single()["n"]
        assert clause_count == 2

        clause = session.run(
            "MATCH (c:Clause {clause_id: 'rbi:test-1#0'}) "
            "RETURN c.clause_number AS number, c.heading AS heading, c.status AS status",
        ).single()
        assert clause["number"] == "1"
        assert clause["heading"] == "Scope"
        assert clause["status"] == "active"


def test_write_document_graph_writes_clause_effective_from(neo4j_driver):
    clauses = [
        ClauseRecord(
            clause_id="rbi:test-eff#0",
            clause_number="1",
            heading="Timelines",
            text="with effect from May 22, 2020, the deadline is extended.",
            page_number=1,
            effective_from=date(2020, 5, 22),
        ),
        ClauseRecord(
            clause_id="rbi:test-eff#1",
            clause_number="2",
            heading="Scope",
            text="No date here.",
            page_number=1,
        ),
    ]
    _write(neo4j_driver, "rbi:test-eff", clauses)

    with neo4j_driver.session() as session:
        with_date = session.run(
            "MATCH (c:Clause {clause_id: 'rbi:test-eff#0'}) RETURN c.effective_from AS v"
        ).single()
        assert with_date["v"] == "2020-05-22"

        without_date = session.run(
            "MATCH (c:Clause {clause_id: 'rbi:test-eff#1'}) RETURN c.effective_from AS v"
        ).single()
        assert without_date["v"] is None


def test_reingesting_replaces_clause_nodes(neo4j_driver):
    first_clauses = [
        ClauseRecord(
            clause_id="rbi:test-2#0", clause_number="1", heading="Old", text="...", page_number=1
        )
    ]
    _write(neo4j_driver, "rbi:test-2", first_clauses)

    second_clauses = [
        ClauseRecord(
            clause_id="rbi:test-2#0-v2",
            clause_number="1",
            heading="New",
            text="...",
            page_number=1,
        )
    ]
    _write(neo4j_driver, "rbi:test-2", second_clauses)

    with neo4j_driver.session() as session:
        stale = session.run("MATCH (c:Clause {clause_id: 'rbi:test-2#0'}) RETURN c").single()
        assert stale is None

        current = session.run(
            "MATCH (:Document {document_id: 'rbi:test-2'})-[:CONTAINS]->(c:Clause) "
            "RETURN c.clause_id AS clause_id"
        ).single()
        assert current["clause_id"] == "rbi:test-2#0-v2"

        doc_count = session.run(
            "MATCH (d:Document {document_id: 'rbi:test-2'}) RETURN count(d) AS n"
        ).single()["n"]
        assert doc_count == 1


def test_documents_from_same_regulator_share_regulator_node(neo4j_driver):
    _write(neo4j_driver, "rbi:test-3", [])
    _write(neo4j_driver, "rbi:test-4", [])

    with neo4j_driver.session() as session:
        regulator_count = session.run(
            "MATCH (r:Regulator {name: 'RBI'}) RETURN count(r) AS n"
        ).single()["n"]
        assert regulator_count == 1

        issued_count = session.run(
            "MATCH (:Regulator {name: 'RBI'})-[:ISSUES]->(d:Document) RETURN count(d) AS n"
        ).single()["n"]
        assert issued_count == 2


def test_write_document_relationships_creates_edge_with_provenance(neo4j_driver):
    _write(neo4j_driver, "rbi:source-1", [])
    _write(neo4j_driver, "rbi:target-1", [])

    write_document_relationships(
        neo4j_driver,
        source_document_id="rbi:source-1",
        relationships=[
            DocumentRelationship(
                relationship_type="SUPERSEDES", target_document_id="rbi:target-1", confidence=0.9
            )
        ],
    )

    with neo4j_driver.session() as session:
        edge = session.run(
            "MATCH (:Document {document_id: 'rbi:source-1'})-[r:SUPERSEDES]->"
            "(:Document {document_id: 'rbi:target-1'}) "
            "RETURN r.extraction_method AS method, r.confidence AS confidence, "
            "r.review_status AS review_status"
        ).single()
        assert edge is not None
        assert edge["method"] == "explicit_reference"
        assert edge["confidence"] == 0.9
        assert edge["review_status"] == "automatic"


def test_write_document_relationships_replaces_stale_edges(neo4j_driver):
    _write(neo4j_driver, "rbi:source-2", [])
    _write(neo4j_driver, "rbi:target-2a", [])
    _write(neo4j_driver, "rbi:target-2b", [])

    write_document_relationships(
        neo4j_driver,
        source_document_id="rbi:source-2",
        relationships=[
            DocumentRelationship(
                relationship_type="SUPERSEDES",
                target_document_id="rbi:target-2a",
                confidence=0.9,
            )
        ],
    )
    write_document_relationships(
        neo4j_driver,
        source_document_id="rbi:source-2",
        relationships=[
            DocumentRelationship(
                relationship_type="AMENDS", target_document_id="rbi:target-2b", confidence=0.85
            )
        ],
    )

    with neo4j_driver.session() as session:
        stale = session.run(
            "MATCH (:Document {document_id: 'rbi:source-2'})-[r:SUPERSEDES]->() RETURN r"
        ).single()
        assert stale is None

        current = session.run(
            "MATCH (:Document {document_id: 'rbi:source-2'})-[r:AMENDS]->"
            "(t:Document) RETURN t.document_id AS target"
        ).single()
        assert current["target"] == "rbi:target-2b"


def test_write_document_relationship_does_not_clear_other_relationships(neo4j_driver):
    _write(neo4j_driver, "rbi:source-3", [])
    _write(neo4j_driver, "rbi:target-3a", [])
    _write(neo4j_driver, "rbi:target-3b", [])

    write_document_relationships(
        neo4j_driver,
        source_document_id="rbi:source-3",
        relationships=[
            DocumentRelationship(
                relationship_type="SUPERSEDES",
                target_document_id="rbi:target-3a",
                confidence=0.9,
            )
        ],
    )

    write_document_relationship(
        neo4j_driver,
        source_document_id="rbi:source-3",
        relationship=DocumentRelationship(
            relationship_type="AMENDS", target_document_id="rbi:target-3b", confidence=0.85
        ),
    )

    with neo4j_driver.session() as session:
        existing = session.run(
            "MATCH (:Document {document_id: 'rbi:source-3'})-[r:SUPERSEDES]->"
            "(t:Document) RETURN t.document_id AS target"
        ).single()
        assert existing is not None
        assert existing["target"] == "rbi:target-3a"

        added = session.run(
            "MATCH (:Document {document_id: 'rbi:source-3'})-[r:AMENDS]->"
            "(t:Document) RETURN t.document_id AS target"
        ).single()
        assert added is not None
        assert added["target"] == "rbi:target-3b"


def test_write_document_graph_creates_clause_reference_edge(neo4j_driver):
    clauses = [
        ClauseRecord(
            clause_id="rbi:test-5#0",
            clause_number="5.1",
            heading="Scope",
            text="...",
            page_number=1,
        ),
        ClauseRecord(
            clause_id="rbi:test-5#1",
            clause_number="5.2",
            heading="Application",
            text="See para 5.1 above.",
            page_number=1,
        ),
    ]

    _write(
        neo4j_driver,
        "rbi:test-5",
        clauses,
        clause_references=[
            ClauseReference(
                source_clause_id="rbi:test-5#1", target_clause_id="rbi:test-5#0", confidence=0.7
            )
        ],
    )

    with neo4j_driver.session() as session:
        edge = session.run(
            "MATCH (:Clause {clause_id: 'rbi:test-5#1'})-[r:REFERENCES]->"
            "(t:Clause {clause_id: 'rbi:test-5#0'}) "
            "RETURN r.extraction_method AS method, r.confidence AS confidence, "
            "r.review_status AS review_status"
        ).single()
        assert edge is not None
        assert edge["method"] == "explicit_reference"
        assert edge["confidence"] == 0.7
        assert edge["review_status"] == "automatic"


def test_reingesting_clears_stale_clause_reference_edges(neo4j_driver):
    first_clauses = [
        ClauseRecord(
            clause_id="rbi:test-6#0",
            clause_number="5.1",
            heading="Scope",
            text="...",
            page_number=1,
        ),
        ClauseRecord(
            clause_id="rbi:test-6#1",
            clause_number="5.2",
            heading="Application",
            text="See para 5.1 above.",
            page_number=1,
        ),
    ]
    _write(
        neo4j_driver,
        "rbi:test-6",
        first_clauses,
        clause_references=[
            ClauseReference(
                source_clause_id="rbi:test-6#1", target_clause_id="rbi:test-6#0", confidence=0.7
            )
        ],
    )

    second_clauses = [
        ClauseRecord(
            clause_id="rbi:test-6#0-v2",
            clause_number="5.1",
            heading="Scope",
            text="...",
            page_number=1,
        )
    ]
    _write(neo4j_driver, "rbi:test-6", second_clauses)

    with neo4j_driver.session() as session:
        stale = session.run(
            "MATCH ()-[r:REFERENCES]->() WHERE startNode(r).clause_id STARTS WITH "
            "'rbi:test-6' RETURN r"
        ).single()
        assert stale is None
