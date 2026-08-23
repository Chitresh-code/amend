import hashlib
from datetime import UTC, date, datetime
from pathlib import Path

from app.ingestion.graph_writer import write_document_graph
from app.ingestion.parser import parse_pdf
from app.ingestion.references import ExtractedReference, extract_reference_number
from app.ingestion.run import (
    _already_succeeded,
    _reconcile_unresolved_references,
    _record_state,
    _replace_clauses,
    _replace_unresolved_references,
    _resolve_reference_number,
    _upsert_document,
)

FIXTURES = Path(__file__).parent.parent / "fixtures"


def _load(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def _ingest_fixture(db_conn, document_id: str, filename: str) -> str:
    content = _load(filename)
    checksum = hashlib.sha256(content).hexdigest()
    pages = parse_pdf(content)
    _upsert_document(
        db_conn,
        document_id=document_id,
        regulator="RBI",
        document_type="master_direction",
        title="Test document",
        reference_number=extract_reference_number(pages),
        publication_date=None,
        source_url="https://rbidocs.rbi.org.in/rdocs/notification/PDFs/test.PDF",
        checksum=checksum,
        retrieved_at=datetime.now(UTC),
    )
    _replace_clauses(db_conn, document_id, pages)
    _record_state(db_conn, document_id, "succeeded", checksum)
    return checksum


def test_ingest_writes_document_and_clauses(db_conn):
    checksum = _ingest_fixture(
        db_conn, "rbi:test-1", "rbi_master_direction_import_goods_services.pdf"
    )

    doc_row = db_conn.execute(
        "SELECT title, source_checksum FROM documents WHERE document_id = %s", ("rbi:test-1",)
    ).fetchone()
    assert doc_row is not None
    assert doc_row[1] == checksum

    clause_count = db_conn.execute(
        "SELECT count(*) FROM clauses WHERE document_id = %s", ("rbi:test-1",)
    ).fetchone()
    assert clause_count is not None
    assert clause_count[0] > 10


def test_reingesting_same_content_is_idempotent(db_conn):
    _ingest_fixture(db_conn, "rbi:test-2", "rbi_master_direction_import_goods_services.pdf")
    first_count = db_conn.execute(
        "SELECT count(*) FROM clauses WHERE document_id = %s", ("rbi:test-2",)
    ).fetchone()

    _ingest_fixture(db_conn, "rbi:test-2", "rbi_master_direction_import_goods_services.pdf")
    second_count = db_conn.execute(
        "SELECT count(*) FROM clauses WHERE document_id = %s", ("rbi:test-2",)
    ).fetchone()

    assert first_count == second_count

    doc_count = db_conn.execute(
        "SELECT count(*) FROM documents WHERE document_id = %s", ("rbi:test-2",)
    ).fetchone()
    assert doc_count is not None
    assert doc_count[0] == 1


def test_already_succeeded_detects_matching_checksum(db_conn):
    checksum = _ingest_fixture(
        db_conn, "rbi:test-3", "rbi_master_direction_import_goods_services.pdf"
    )

    assert _already_succeeded(db_conn, "rbi:test-3", checksum) is True
    assert _already_succeeded(db_conn, "rbi:test-3", "different-checksum") is False
    assert _already_succeeded(db_conn, "rbi:unknown-doc", checksum) is False


def test_ingest_populates_reference_number_from_pdf_header(db_conn):
    _ingest_fixture(db_conn, "rbi:test-4", "rbi_master_direction_import_goods_services.pdf")

    row = db_conn.execute(
        "SELECT reference_number FROM documents WHERE document_id = %s", ("rbi:test-4",)
    ).fetchone()
    assert row is not None
    assert row[0] == "RBI/FED/2016-17/12"


def test_ingest_populates_clause_effective_from_from_cue_phrase(db_conn):
    _ingest_fixture(db_conn, "rbi:test-12", "rbi_master_direction_import_goods_services.pdf")

    rows = db_conn.execute(
        "SELECT effective_from FROM clauses WHERE document_id = %s AND effective_from IS NOT NULL",
        ("rbi:test-12",),
    ).fetchall()
    assert {row[0] for row in rows} == {date(2020, 5, 22), date(2016, 12, 1)}


def test_resolve_reference_number_finds_ingested_target(db_conn):
    _ingest_fixture(db_conn, "rbi:test-5", "rbi_master_direction_import_goods_services.pdf")

    resolved = _resolve_reference_number(db_conn, "RBI/FED/2016-17/12", "rbi:some-other-doc")
    assert resolved == "rbi:test-5"


def test_resolve_reference_number_returns_none_when_unresolved(db_conn):
    assert _resolve_reference_number(db_conn, "RBI/DOES-NOT-EXIST/1", "rbi:test-6") is None


def test_resolve_reference_number_excludes_self(db_conn):
    _ingest_fixture(db_conn, "rbi:test-7", "rbi_master_direction_import_goods_services.pdf")

    assert _resolve_reference_number(db_conn, "RBI/FED/2016-17/12", "rbi:test-7") is None


def _seed_document_node(driver, document_id: str, *, reference_number: str | None = None) -> None:
    write_document_graph(
        driver,
        document_id=document_id,
        regulator="RBI",
        document_type="master_direction",
        title="Test document",
        reference_number=reference_number,
        publication_date=None,
        source_url="https://rbidocs.rbi.org.in/rdocs/notification/PDFs/test.PDF",
        checksum="deadbeef",
        clauses=[],
        clause_references=[],
    )


def test_replace_unresolved_references_replaces_stale_rows(db_conn):
    _upsert_document(
        db_conn,
        document_id="rbi:test-8",
        regulator="RBI",
        document_type="master_direction",
        title="Test document",
        reference_number=None,
        publication_date=None,
        source_url="https://rbidocs.rbi.org.in/rdocs/notification/PDFs/test.PDF",
        checksum="deadbeef",
        retrieved_at=datetime.now(UTC),
    )

    _replace_unresolved_references(
        db_conn,
        "rbi:test-8",
        [
            ExtractedReference(
                reference_number="RBI/OLD/1", relationship_type="AMENDS", confidence=0.85
            )
        ],
    )
    _replace_unresolved_references(
        db_conn,
        "rbi:test-8",
        [
            ExtractedReference(
                reference_number="RBI/NEW/1", relationship_type="SUPERSEDES", confidence=0.9
            )
        ],
    )

    rows = db_conn.execute(
        "SELECT reference_number, relationship_type, confidence FROM unresolved_references "
        "WHERE source_document_id = %s",
        ("rbi:test-8",),
    ).fetchall()
    assert rows == [("RBI/NEW/1", "SUPERSEDES", 0.9)]


def test_reconcile_unresolved_references_creates_relationship_when_target_arrives(
    db_conn, neo4j_driver
):
    _upsert_document(
        db_conn,
        document_id="rbi:test-9",
        regulator="RBI",
        document_type="master_direction",
        title="Source document",
        reference_number=None,
        publication_date=None,
        source_url="https://rbidocs.rbi.org.in/rdocs/notification/PDFs/source.PDF",
        checksum="deadbeef",
        retrieved_at=datetime.now(UTC),
    )
    _seed_document_node(neo4j_driver, "rbi:test-9")
    _replace_unresolved_references(
        db_conn,
        "rbi:test-9",
        [
            ExtractedReference(
                reference_number="RBI/2015-16/999", relationship_type="SUPERSEDES", confidence=0.9
            )
        ],
    )

    _upsert_document(
        db_conn,
        document_id="rbi:test-10",
        regulator="RBI",
        document_type="master_direction",
        title="Target document",
        reference_number="RBI/2015-16/999",
        publication_date=None,
        source_url="https://rbidocs.rbi.org.in/rdocs/notification/PDFs/target.PDF",
        checksum="deadbeef",
        retrieved_at=datetime.now(UTC),
    )
    _seed_document_node(neo4j_driver, "rbi:test-10", reference_number="RBI/2015-16/999")

    _reconcile_unresolved_references(db_conn, neo4j_driver, "rbi:test-10", "RBI/2015-16/999")

    remaining = db_conn.execute(
        "SELECT count(*) FROM unresolved_references WHERE source_document_id = %s",
        ("rbi:test-9",),
    ).fetchone()
    assert remaining is not None
    assert remaining[0] == 0

    with neo4j_driver.session() as session:
        edge = session.run(
            "MATCH (:Document {document_id: 'rbi:test-9'})-[r:SUPERSEDES]->"
            "(:Document {document_id: 'rbi:test-10'}) "
            "RETURN r.confidence AS confidence, r.extraction_method AS method"
        ).single()
        assert edge is not None
        assert edge["confidence"] == 0.9
        assert edge["method"] == "explicit_reference"


def test_reconcile_unresolved_references_excludes_self(db_conn, neo4j_driver):
    _upsert_document(
        db_conn,
        document_id="rbi:test-11",
        regulator="RBI",
        document_type="master_direction",
        title="Self-referencing document",
        reference_number="RBI/2015-16/SELF",
        publication_date=None,
        source_url="https://rbidocs.rbi.org.in/rdocs/notification/PDFs/self.PDF",
        checksum="deadbeef",
        retrieved_at=datetime.now(UTC),
    )
    _seed_document_node(neo4j_driver, "rbi:test-11", reference_number="RBI/2015-16/SELF")
    _replace_unresolved_references(
        db_conn,
        "rbi:test-11",
        [
            ExtractedReference(
                reference_number="RBI/2015-16/SELF", relationship_type="AMENDS", confidence=0.85
            )
        ],
    )

    _reconcile_unresolved_references(db_conn, neo4j_driver, "rbi:test-11", "RBI/2015-16/SELF")

    remaining = db_conn.execute(
        "SELECT count(*) FROM unresolved_references WHERE source_document_id = %s",
        ("rbi:test-11",),
    ).fetchone()
    assert remaining is not None
    assert remaining[0] == 1
