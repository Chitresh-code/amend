from datetime import UTC, datetime

import psycopg
import pytest
import pytest_asyncio

from app.config import settings
from app.pipeline.diff import load_clause_snapshots


@pytest_asyncio.fixture
async def async_db_conn():
    conn = await psycopg.AsyncConnection.connect(settings.postgres_dsn, autocommit=True)
    try:
        yield conn
    finally:
        await conn.close()


def _seed_document_and_clauses(db_conn, *, document_id: str) -> None:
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
        "INSERT INTO clauses (clause_id, document_id, clause_number, heading, text, page_number) "
        "VALUES (%s, %s, '1', 'Heading', 'Report within 15 days.', 3)",
        (f"{document_id}:0", document_id),
    )


@pytest.mark.asyncio
async def test_load_clause_snapshots_returns_ordered_clauses(db_conn, async_db_conn):
    _seed_document_and_clauses(db_conn, document_id="rbi:diff-db-1")

    snapshots = await load_clause_snapshots(async_db_conn, "rbi:diff-db-1")

    assert len(snapshots) == 1
    assert snapshots[0].clause_id == "rbi:diff-db-1:0"
    assert snapshots[0].clause_number == "1"
    assert snapshots[0].heading == "Heading"
    assert snapshots[0].text == "Report within 15 days."
    assert snapshots[0].page_number == 3


@pytest.mark.asyncio
async def test_load_clause_snapshots_returns_empty_for_unknown_document(async_db_conn):
    assert await load_clause_snapshots(async_db_conn, "rbi:does-not-exist") == []
