import pytest
import pytest_asyncio
from neo4j import AsyncGraphDatabase

from app.config import settings
from app.retrieval.supersession import resolve_supersession


@pytest_asyncio.fixture
async def async_neo4j_driver():
    driver = AsyncGraphDatabase.driver(
        settings.neo4j_uri, auth=(settings.neo4j_user, settings.neo4j_password)
    )
    try:
        yield driver
    finally:
        await driver.close()


def _seed_document_relationship(
    neo4j_driver, source: str, target: str, relationship_type: str, confidence: float
) -> None:
    with neo4j_driver.session() as session:
        session.run(
            f"MERGE (a:Document {{document_id: $source}}) "
            f"MERGE (b:Document {{document_id: $target}}) "
            f"MERGE (a)-[rel:{relationship_type}]->(b) "
            "SET rel.confidence = $confidence, rel.extraction_method = 'explicit_reference', "
            "    rel.review_status = 'automatic', a.title = $source + '-title', "
            "    b.title = $target + '-title'",
            source=source,
            target=target,
            confidence=confidence,
        )


@pytest.mark.asyncio
async def test_resolve_supersession_returns_empty_for_no_document_ids(async_neo4j_driver):
    assert await resolve_supersession(async_neo4j_driver, []) == {}


@pytest.mark.asyncio
async def test_resolve_supersession_finds_incoming_supersedes(neo4j_driver, async_neo4j_driver):
    _seed_document_relationship(neo4j_driver, "doc-new", "doc-old", "SUPERSEDES", 0.9)

    by_document = await resolve_supersession(async_neo4j_driver, ["doc-old"])

    assert list(by_document.keys()) == ["doc-old"]
    notice = by_document["doc-old"][0]
    assert notice.relationship_type == "SUPERSEDES"
    assert notice.related_document_id == "doc-new"
    assert notice.related_document_title == "doc-new-title"
    assert notice.confidence == 0.9


@pytest.mark.asyncio
async def test_resolve_supersession_finds_incoming_withdraws(neo4j_driver, async_neo4j_driver):
    _seed_document_relationship(neo4j_driver, "doc-withdrawing", "doc-withdrawn", "WITHDRAWS", 0.85)

    by_document = await resolve_supersession(async_neo4j_driver, ["doc-withdrawn"])

    assert by_document["doc-withdrawn"][0].relationship_type == "WITHDRAWS"


@pytest.mark.asyncio
async def test_resolve_supersession_ignores_amends_and_clarifies(neo4j_driver, async_neo4j_driver):
    _seed_document_relationship(neo4j_driver, "doc-a", "doc-b", "AMENDS", 0.85)
    _seed_document_relationship(neo4j_driver, "doc-c", "doc-b", "CLARIFIES", 0.8)

    by_document = await resolve_supersession(async_neo4j_driver, ["doc-b"])

    assert by_document == {}


@pytest.mark.asyncio
async def test_resolve_supersession_ignores_outgoing_relationships(
    neo4j_driver, async_neo4j_driver
):
    _seed_document_relationship(neo4j_driver, "doc-b", "doc-c", "SUPERSEDES", 0.9)

    by_document = await resolve_supersession(async_neo4j_driver, ["doc-b"])

    assert by_document == {}


@pytest.mark.asyncio
async def test_resolve_supersession_only_includes_requested_document_ids(
    neo4j_driver, async_neo4j_driver
):
    _seed_document_relationship(neo4j_driver, "doc-new", "doc-old", "SUPERSEDES", 0.9)

    by_document = await resolve_supersession(async_neo4j_driver, ["doc-unrelated"])

    assert by_document == {}
