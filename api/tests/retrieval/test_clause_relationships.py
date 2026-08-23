import pytest
import pytest_asyncio
from neo4j import AsyncGraphDatabase

from app.config import settings
from app.retrieval.clause_relationships import get_clause_references


@pytest_asyncio.fixture
async def async_neo4j_driver():
    driver = AsyncGraphDatabase.driver(
        settings.neo4j_uri, auth=(settings.neo4j_user, settings.neo4j_password)
    )
    try:
        yield driver
    finally:
        await driver.close()


def _seed_reference(neo4j_driver, source: str, target: str, confidence: float) -> None:
    with neo4j_driver.session() as session:
        session.run(
            "MERGE (a:Clause {clause_id: $source}) SET a.clause_number = $source "
            "MERGE (b:Clause {clause_id: $target}) SET b.clause_number = $target "
            "MERGE (a)-[rel:REFERENCES]->(b) "
            "SET rel.confidence = $confidence, rel.extraction_method = 'explicit_reference', "
            "    rel.review_status = 'automatic'",
            source=source,
            target=target,
            confidence=confidence,
        )


@pytest.mark.asyncio
async def test_get_clause_references_returns_empty_when_none(async_neo4j_driver):
    assert await get_clause_references(async_neo4j_driver, "clause-a") == []


@pytest.mark.asyncio
async def test_get_clause_references_finds_outgoing(neo4j_driver, async_neo4j_driver):
    _seed_reference(neo4j_driver, "clause-a", "clause-b", 0.7)

    refs = await get_clause_references(async_neo4j_driver, "clause-a")

    assert len(refs) == 1
    assert refs[0].direction == "outgoing"
    assert refs[0].related_clause_id == "clause-b"
    assert refs[0].related_clause_number == "clause-b"
    assert refs[0].confidence == 0.7


@pytest.mark.asyncio
async def test_get_clause_references_finds_incoming(neo4j_driver, async_neo4j_driver):
    _seed_reference(neo4j_driver, "clause-a", "clause-b", 0.7)

    refs = await get_clause_references(async_neo4j_driver, "clause-b")

    assert len(refs) == 1
    assert refs[0].direction == "incoming"
    assert refs[0].related_clause_id == "clause-a"


@pytest.mark.asyncio
async def test_get_clause_references_ignores_unrelated_clauses(neo4j_driver, async_neo4j_driver):
    _seed_reference(neo4j_driver, "clause-a", "clause-b", 0.7)

    refs = await get_clause_references(async_neo4j_driver, "clause-c")

    assert refs == []
