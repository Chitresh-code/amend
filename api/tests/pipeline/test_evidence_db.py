from datetime import UTC, date, datetime

import psycopg
import pytest
import pytest_asyncio

from app.config import settings
from app.pipeline.evidence import load_clause_fields, load_document_metadata


@pytest_asyncio.fixture
async def async_db_conn():
    conn = await psycopg.AsyncConnection.connect(settings.postgres_dsn, autocommit=True)
    try:
        yield conn
    finally:
        await conn.close()


def _seed_document_and_clause(db_conn) -> None:
    db_conn.execute(
        """
        INSERT INTO documents
            (document_id, regulator, document_type, title, reference_number, publication_date,
             source_url, source_checksum, retrieved_at, parser_version, ingestion_version)
        VALUES
            ('rbi:evidence-1', 'RBI', 'circular', 'Evidence doc', 'RBI/2023-24/1', '2023-04-01',
             'https://rbi.org.in/x.pdf', 'a', %(now)s, '1.0.0', '1.0.0')
        """,
        {"now": datetime.now(UTC)},
    )
    db_conn.execute(
        "INSERT INTO clauses (clause_id, document_id, clause_number, text, page_number, "
        "effective_from) "
        "VALUES ('rbi:evidence-1:0', 'rbi:evidence-1', '1', 'text', 3, '2023-05-01')"
    )


@pytest.mark.asyncio
async def test_load_clause_fields_returns_effective_from_and_page(db_conn, async_db_conn):
    _seed_document_and_clause(db_conn)

    fields = await load_clause_fields(async_db_conn, ["rbi:evidence-1:0"])

    assert fields["rbi:evidence-1:0"].effective_from == date(2023, 5, 1)
    assert fields["rbi:evidence-1:0"].page_number == 3


@pytest.mark.asyncio
async def test_load_clause_fields_returns_empty_for_no_ids(async_db_conn):
    assert await load_clause_fields(async_db_conn, []) == {}


@pytest.mark.asyncio
async def test_load_document_metadata_returns_document_row(db_conn, async_db_conn):
    _seed_document_and_clause(db_conn)

    metadata = await load_document_metadata(async_db_conn, ["rbi:evidence-1"])

    doc = metadata["rbi:evidence-1"]
    assert doc.title == "Evidence doc"
    assert doc.regulator == "RBI"
    assert doc.reference_number == "RBI/2023-24/1"
    assert doc.publication_date == date(2023, 4, 1)
    assert doc.source_url == "https://rbi.org.in/x.pdf"
