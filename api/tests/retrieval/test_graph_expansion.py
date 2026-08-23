import pytest
import pytest_asyncio
from neo4j import AsyncGraphDatabase

from app.config import settings
from app.retrieval.graph_expansion import expand_candidates
from app.retrieval.vector_search import ClauseMatch


@pytest_asyncio.fixture
async def async_neo4j_driver():
    driver = AsyncGraphDatabase.driver(
        settings.neo4j_uri, auth=(settings.neo4j_user, settings.neo4j_password)
    )
    try:
        yield driver
    finally:
        await driver.close()


def _clause(clause_id: str, document_id: str, *, clause_number: str = "1") -> ClauseMatch:
    return ClauseMatch(
        clause_id=clause_id,
        document_id=document_id,
        clause_number=clause_number,
        heading=None,
        text="candidate text",
        score=0.1,
    )


def _seed_clauses(neo4j_driver, *rows: tuple[str, str, str]) -> None:
    with neo4j_driver.session() as session:
        for clause_id, document_id, clause_number in rows:
            session.run(
                "MERGE (d:Document {document_id: $document_id}) "
                "MERGE (c:Clause {clause_id: $clause_id}) "
                "SET c.document_id = $document_id, c.clause_number = $clause_number, "
                "    c.heading = null, c.text = $text "
                "MERGE (d)-[:CONTAINS]->(c)",
                document_id=document_id,
                clause_id=clause_id,
                clause_number=clause_number,
                text=f"text of {clause_id}",
            )


def _seed_reference(neo4j_driver, source: str, target: str, confidence: float) -> None:
    with neo4j_driver.session() as session:
        session.run(
            "MATCH (a:Clause {clause_id: $source}), (b:Clause {clause_id: $target}) "
            "MERGE (a)-[rel:REFERENCES]->(b) "
            "SET rel.confidence = $confidence, rel.extraction_method = 'explicit_reference', "
            "    rel.review_status = 'automatic'",
            source=source,
            target=target,
            confidence=confidence,
        )


def _seed_document_relationship(
    neo4j_driver, source: str, target: str, relationship_type: str, confidence: float
) -> None:
    with neo4j_driver.session() as session:
        session.run(
            f"MERGE (a:Document {{document_id: $source}}) "
            f"MERGE (b:Document {{document_id: $target}}) "
            f"MERGE (a)-[rel:{relationship_type}]->(b) "
            "SET rel.confidence = $confidence, rel.extraction_method = 'explicit_reference', "
            "    rel.review_status = 'automatic', a.title = $source, b.title = $target",
            source=source,
            target=target,
            confidence=confidence,
        )


@pytest.mark.asyncio
async def test_expand_candidates_returns_empty_for_no_candidates(async_neo4j_driver):
    expansion = await expand_candidates(async_neo4j_driver, [])
    assert expansion.referenced_clauses == []
    assert expansion.document_relations == []


@pytest.mark.asyncio
async def test_expand_candidates_finds_referenced_clauses_both_directions(
    neo4j_driver, async_neo4j_driver
):
    _seed_clauses(
        neo4j_driver,
        ("doc-1:a", "doc-1", "1"),
        ("doc-1:b", "doc-1", "2"),
        ("doc-1:c", "doc-1", "3"),
    )
    _seed_reference(neo4j_driver, "doc-1:a", "doc-1:b", 0.7)
    _seed_reference(neo4j_driver, "doc-1:c", "doc-1:a", 0.7)

    expansion = await expand_candidates(async_neo4j_driver, [_clause("doc-1:a", "doc-1")])

    found = {(r.clause_id, r.direction, r.from_clause_id) for r in expansion.referenced_clauses}
    assert found == {
        ("doc-1:b", "outgoing", "doc-1:a"),
        ("doc-1:c", "incoming", "doc-1:a"),
    }


@pytest.mark.asyncio
async def test_expand_candidates_excludes_clauses_already_in_candidate_set(
    neo4j_driver, async_neo4j_driver
):
    _seed_clauses(neo4j_driver, ("doc-1:a", "doc-1", "1"), ("doc-1:b", "doc-1", "2"))
    _seed_reference(neo4j_driver, "doc-1:a", "doc-1:b", 0.7)

    expansion = await expand_candidates(
        async_neo4j_driver, [_clause("doc-1:a", "doc-1"), _clause("doc-1:b", "doc-1")]
    )

    assert expansion.referenced_clauses == []


@pytest.mark.asyncio
async def test_expand_candidates_keeps_highest_confidence_on_duplicate_target(
    neo4j_driver, async_neo4j_driver
):
    _seed_clauses(
        neo4j_driver,
        ("doc-1:a", "doc-1", "1"),
        ("doc-1:b", "doc-1", "2"),
        ("doc-1:c", "doc-1", "3"),
    )
    _seed_reference(neo4j_driver, "doc-1:a", "doc-1:c", 0.6)
    _seed_reference(neo4j_driver, "doc-1:b", "doc-1:c", 0.9)

    expansion = await expand_candidates(
        async_neo4j_driver, [_clause("doc-1:a", "doc-1"), _clause("doc-1:b", "doc-1")]
    )

    assert len(expansion.referenced_clauses) == 1
    assert expansion.referenced_clauses[0].clause_id == "doc-1:c"
    assert expansion.referenced_clauses[0].confidence == 0.9


@pytest.mark.asyncio
async def test_expand_candidates_sorts_referenced_clauses_by_confidence_desc(
    neo4j_driver, async_neo4j_driver
):
    _seed_clauses(
        neo4j_driver,
        ("doc-1:a", "doc-1", "1"),
        ("doc-1:b", "doc-1", "2"),
        ("doc-1:c", "doc-1", "3"),
    )
    _seed_reference(neo4j_driver, "doc-1:a", "doc-1:b", 0.5)
    _seed_reference(neo4j_driver, "doc-1:a", "doc-1:c", 0.9)

    expansion = await expand_candidates(async_neo4j_driver, [_clause("doc-1:a", "doc-1")])

    assert [r.clause_id for r in expansion.referenced_clauses] == ["doc-1:c", "doc-1:b"]


@pytest.mark.asyncio
async def test_expand_candidates_finds_document_relationships_both_directions(
    neo4j_driver, async_neo4j_driver
):
    _seed_clauses(neo4j_driver, ("doc-1:a", "doc-1", "1"))
    _seed_document_relationship(neo4j_driver, "doc-1", "doc-2", "SUPERSEDES", 0.9)
    _seed_document_relationship(neo4j_driver, "doc-0", "doc-1", "AMENDS", 0.85)

    expansion = await expand_candidates(async_neo4j_driver, [_clause("doc-1:a", "doc-1")])

    found = {
        (r.relationship_type, r.direction, r.related_document_id)
        for r in expansion.document_relations
    }
    assert found == {
        ("SUPERSEDES", "outgoing", "doc-2"),
        ("AMENDS", "incoming", "doc-0"),
    }
