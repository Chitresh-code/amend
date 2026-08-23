import logging
import time
from dataclasses import dataclass
from datetime import date, datetime

import psycopg
from neo4j import Driver
from playwright.sync_api import Browser, sync_playwright

from app.config import settings
from app.graph.db import get_driver
from app.ingestion.clauses import ClauseRecord, segment_clauses
from app.ingestion.dates import extract_effective_from, parse_date
from app.ingestion.graph_writer import (
    DocumentRelationship,
    write_document_graph,
    write_document_relationship,
    write_document_relationships,
)
from app.ingestion.ids import generate_clause_id, generate_document_id
from app.ingestion.loaders import discover_rbi, discover_sebi
from app.ingestion.loaders.discovery import DiscoveredDocument
from app.ingestion.loaders.fetch import fetch_document, fetch_html
from app.ingestion.parser import ParsedPage, parse_pdf
from app.ingestion.references import (
    ExtractedReference,
    extract_clause_references,
    extract_reference_number,
    extract_referenced_documents,
    parse_relationship_type,
)

logger = logging.getLogger(__name__)

PARSER_VERSION = "1.0.0"
INGESTION_VERSION = "1.0.0"

_RESOLVERS = {
    "RBI": discover_rbi.resolve_pdf_url,
    "SEBI": discover_sebi.resolve_pdf_url,
}


@dataclass
class RunSummary:
    succeeded: int = 0
    skipped: int = 0
    failed: int = 0


def _already_succeeded(conn: psycopg.Connection, document_id: str, checksum: str) -> bool:
    row = conn.execute(
        "SELECT status, checksum_at_run FROM ingestion_state WHERE document_id = %s",
        (document_id,),
    ).fetchone()
    return row is not None and row[0] == "succeeded" and row[1] == checksum


def _record_state(
    conn: psycopg.Connection,
    document_id: str,
    status: str,
    checksum: str | None,
    error: str | None = None,
) -> None:
    # 'graph_write' is the last stage the pipeline reaches today (fetch -> parse
    # -> segment -> graph_write; see ingestion_state's stage column comment).
    # A row's stage always names the furthest stage reached, not a full history.
    conn.execute(
        """
        INSERT INTO ingestion_state
            (document_id, stage, status, last_run_at, last_error, checksum_at_run)
        VALUES (%s, 'graph_write', %s, now(), %s, %s)
        ON CONFLICT (document_id) DO UPDATE SET
            stage = EXCLUDED.stage,
            status = EXCLUDED.status,
            last_run_at = EXCLUDED.last_run_at,
            last_error = EXCLUDED.last_error,
            checksum_at_run = EXCLUDED.checksum_at_run
        """,
        (document_id, status, error, checksum),
    )


def _upsert_document(
    conn: psycopg.Connection,
    *,
    document_id: str,
    regulator: str,
    document_type: str,
    title: str,
    reference_number: str | None,
    publication_date: date | None,
    source_url: str,
    checksum: str,
    retrieved_at: datetime,
) -> None:
    conn.execute(
        """
        INSERT INTO documents
            (document_id, regulator, document_type, title, reference_number,
             publication_date, source_url, source_checksum, retrieved_at,
             parser_version, ingestion_version)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (document_id) DO UPDATE SET
            title = EXCLUDED.title,
            reference_number = EXCLUDED.reference_number,
            publication_date = EXCLUDED.publication_date,
            source_url = EXCLUDED.source_url,
            source_checksum = EXCLUDED.source_checksum,
            retrieved_at = EXCLUDED.retrieved_at,
            parser_version = EXCLUDED.parser_version,
            ingestion_version = EXCLUDED.ingestion_version
        """,
        (
            document_id,
            regulator,
            document_type,
            title,
            reference_number,
            publication_date,
            source_url,
            checksum,
            retrieved_at,
            PARSER_VERSION,
            INGESTION_VERSION,
        ),
    )


def _resolve_reference_number(
    conn: psycopg.Connection, reference_number: str, exclude_document_id: str
) -> str | None:
    row = conn.execute(
        "SELECT document_id FROM documents WHERE reference_number = %s AND document_id != %s",
        (reference_number, exclude_document_id),
    ).fetchone()
    return row[0] if row is not None else None


def _replace_unresolved_references(
    conn: psycopg.Connection, source_document_id: str, unresolved: list[ExtractedReference]
) -> None:
    conn.execute(
        "DELETE FROM unresolved_references WHERE source_document_id = %s", (source_document_id,)
    )
    for item in unresolved:
        conn.execute(
            """
            INSERT INTO unresolved_references
                (source_document_id, reference_number, relationship_type, confidence)
            VALUES (%s, %s, %s, %s)
            """,
            (source_document_id, item.reference_number, item.relationship_type, item.confidence),
        )


def _reconcile_unresolved_references(
    conn: psycopg.Connection,
    driver: Driver,
    target_document_id: str,
    target_reference_number: str,
) -> None:
    """A document's own reference number may have been cited by other
    documents ingested before it existed; those references were stored as
    unresolved (see _replace_unresolved_references) instead of being dropped.
    Now that this document exists, resolve and clear any that name it."""
    rows = conn.execute(
        """
        SELECT source_document_id, relationship_type, confidence FROM unresolved_references
        WHERE reference_number = %s AND source_document_id != %s
        """,
        (target_reference_number, target_document_id),
    ).fetchall()
    for source_document_id, relationship_type, confidence in rows:
        write_document_relationship(
            driver,
            source_document_id=source_document_id,
            relationship=DocumentRelationship(
                relationship_type=parse_relationship_type(relationship_type),
                target_document_id=target_document_id,
                confidence=confidence,
            ),
        )
    conn.execute(
        "DELETE FROM unresolved_references "
        "WHERE reference_number = %s AND source_document_id != %s",
        (target_reference_number, target_document_id),
    )


def _replace_clauses(
    conn: psycopg.Connection, document_id: str, pages: list[ParsedPage]
) -> list[ClauseRecord]:
    raw_clauses = segment_clauses(pages)
    clause_ids = [generate_clause_id(document_id, i) for i in range(len(raw_clauses))]

    records = [
        ClauseRecord(
            clause_id=clause_ids[i],
            clause_number=clause.clause_number,
            heading=clause.heading,
            text=clause.text,
            page_number=clause.page_number,
        )
        for i, clause in enumerate(raw_clauses)
    ]
    effective_from_by_id = extract_effective_from(records)
    for record in records:
        record.effective_from = effective_from_by_id.get(record.clause_id)

    conn.execute("DELETE FROM clauses WHERE document_id = %s", (document_id,))
    for i, record in enumerate(records):
        raw_clause = raw_clauses[i]
        parent_id = (
            clause_ids[raw_clause.parent_index] if raw_clause.parent_index is not None else None
        )
        conn.execute(
            """
            INSERT INTO clauses
                (clause_id, document_id, parent_clause_id, clause_number, heading, text,
                 page_number, effective_from)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                record.clause_id,
                document_id,
                parent_id,
                record.clause_number,
                record.heading,
                record.text,
                record.page_number,
                record.effective_from,
            ),
        )

    return records


def _ingest_one(
    conn: psycopg.Connection, doc: DiscoveredDocument, browser: Browser, driver: Driver
) -> str:
    """Returns 'succeeded' or 'skipped'; raises on failure (caller records and continues)."""
    landing_html = fetch_html(doc.landing_url)
    pdf_url = _RESOLVERS[doc.regulator](landing_html)
    if pdf_url is None:
        raise RuntimeError(f"could not resolve a PDF URL from {doc.landing_url}")

    fetched = fetch_document(pdf_url, browser=browser)
    document_id = generate_document_id(doc.regulator, doc.landing_url, pdf_url)

    if _already_succeeded(conn, document_id, fetched.checksum):
        return "skipped"

    publication_date = parse_date(doc.publication_date_text)
    pages = parse_pdf(fetched.content)
    reference_number = extract_reference_number(pages)

    with conn.transaction():
        _upsert_document(
            conn,
            document_id=document_id,
            regulator=doc.regulator,
            document_type=doc.document_type,
            title=doc.title,
            reference_number=reference_number,
            publication_date=publication_date,
            source_url=pdf_url,
            checksum=fetched.checksum,
            retrieved_at=fetched.retrieved_at,
        )
        clauses = _replace_clauses(conn, document_id, pages)

    # Postgres is committed at this point; a failure here (caught by run()'s
    # per-document handler below) leaves ingestion_state without a 'succeeded'
    # row, so the next run retries both the Postgres write (idempotent) and
    # this graph write, rather than needing separate per-stage tracking.
    write_document_graph(
        driver,
        document_id=document_id,
        regulator=doc.regulator,
        document_type=doc.document_type,
        title=doc.title,
        reference_number=reference_number,
        publication_date=publication_date,
        source_url=pdf_url,
        checksum=fetched.checksum,
        clauses=clauses,
        clause_references=extract_clause_references(clauses),
    )

    # References that resolve to an already-ingested document produce a
    # relationship immediately; references that don't are persisted as
    # unresolved and reconciled below whenever the target document eventually
    # gets ingested (self-references never resolve or reconcile - excluded by
    # both this query and _reconcile_unresolved_references below - and are
    # left as harmless permanently-unresolved rows).
    resolved: list[DocumentRelationship] = []
    unresolved: list[ExtractedReference] = []
    for extracted in extract_referenced_documents("\n".join(c.text for c in clauses)):
        target_document_id = _resolve_reference_number(
            conn, extracted.reference_number, document_id
        )
        if target_document_id is not None:
            resolved.append(
                DocumentRelationship(
                    relationship_type=extracted.relationship_type,
                    target_document_id=target_document_id,
                    confidence=extracted.confidence,
                )
            )
        else:
            unresolved.append(extracted)

    write_document_relationships(driver, source_document_id=document_id, relationships=resolved)
    _replace_unresolved_references(conn, document_id, unresolved)

    # A document with no reference_number of its own (extraction failed) has
    # no key for another document's unresolved reference to match against.
    if reference_number is not None:
        _reconcile_unresolved_references(conn, driver, document_id, reference_number)

    _record_state(conn, document_id, "succeeded", fetched.checksum)

    return "succeeded"


def run(conn: psycopg.Connection, *, regulators: tuple[str, ...] = ("RBI", "SEBI")) -> RunSummary:
    # conn must be opened with autocommit=True: individual statements (e.g. the
    # ingestion_state read below) commit immediately instead of holding an
    # ambient transaction open that would turn the per-document `with
    # conn.transaction()` blocks into no-op savepoints instead of real commits.
    discovered: list[DiscoveredDocument] = []
    if "RBI" in regulators:
        discovered.extend(discover_rbi.discover_rbi())
    if "SEBI" in regulators:
        discovered.extend(discover_sebi.discover_sebi())

    summary = RunSummary()
    # One browser and one graph driver for the whole run, reused across every
    # document - matches the existing rationale for a single Playwright
    # browser instance (avoids hundreds of startups for a full corpus run).
    driver = get_driver()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                for i, doc in enumerate(discovered):
                    try:
                        result = _ingest_one(conn, doc, browser, driver)
                        if result == "succeeded":
                            summary.succeeded += 1
                        else:
                            summary.skipped += 1
                    except Exception as exc:
                        # A single document's failure - network timeout, a bad PDF, a
                        # DB constraint - must never abort the rest of a ~500-document
                        # run. Recording the failure is itself best-effort: if even
                        # that raises, log and move on rather than propagate.
                        logger.warning("ingestion failed for %s: %s", doc.landing_url, exc)
                        try:
                            document_id = generate_document_id(
                                doc.regulator, doc.landing_url, doc.landing_url
                            )
                            _record_state(conn, document_id, "failed", None, error=str(exc)[:2000])
                        except Exception:
                            logger.exception(
                                "also failed to record failure state for %s", doc.landing_url
                            )
                        summary.failed += 1

                    if i < len(discovered) - 1:
                        time.sleep(settings.ingestion_request_delay_seconds)
            finally:
                browser.close()
    finally:
        driver.close()

    return summary
