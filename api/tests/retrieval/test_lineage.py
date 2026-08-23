import pytest
import pytest_asyncio
from neo4j import AsyncGraphDatabase

from app.config import settings
from app.retrieval.lineage import resolve_document_lineage


@pytest_asyncio.fixture
async def async_neo4j_driver():
    driver = AsyncGraphDatabase.driver(
        settings.neo4j_uri, auth=(settings.neo4j_user, settings.neo4j_password)
    )
    try:
        yield driver
    finally:
        await driver.close()


def _seed_document(neo4j_driver, document_id: str, title: str, *, regulator: str = "RBI") -> None:
    with neo4j_driver.session() as session:
        session.run(
            "MERGE (r:Regulator {name: $regulator}) "
            "MERGE (d:Document {document_id: $document_id}) "
            "SET d.title = $title, d.document_type = 'circular', "
            "    d.reference_number = $document_id "
            "MERGE (r)-[:ISSUES]->(d)",
            regulator=regulator,
            document_id=document_id,
            title=title,
        )


def _seed_edge(
    neo4j_driver, source: str, target: str, relationship_type: str, confidence: float
) -> None:
    with neo4j_driver.session() as session:
        session.run(
            f"MATCH (a:Document {{document_id: $source}}), (b:Document {{document_id: $target}}) "
            f"MERGE (a)-[r:{relationship_type}]->(b) "
            f"SET r.confidence = $confidence",
            source=source,
            target=target,
            confidence=confidence,
        )


@pytest.mark.asyncio
async def test_resolve_document_lineage_returns_single_node_when_isolated(
    neo4j_driver, async_neo4j_driver
):
    _seed_document(neo4j_driver, "doc-isolated", "Isolated circular")

    lineage = await resolve_document_lineage(async_neo4j_driver, "doc-isolated")

    assert [n.document_id for n in lineage.nodes] == ["doc-isolated"]
    assert lineage.nodes[0].status == "active"
    assert lineage.edges == []


@pytest.mark.asyncio
async def test_resolve_document_lineage_follows_multi_hop_chain(neo4j_driver, async_neo4j_driver):
    _seed_document(neo4j_driver, "doc-a", "Original circular")
    _seed_document(neo4j_driver, "doc-b", "Amending circular")
    _seed_document(neo4j_driver, "doc-c", "Current consolidated publication")
    _seed_edge(neo4j_driver, "doc-b", "doc-a", "SUPERSEDES", 0.9)
    _seed_edge(neo4j_driver, "doc-c", "doc-b", "SUPERSEDES", 0.85)

    lineage = await resolve_document_lineage(async_neo4j_driver, "doc-a")

    assert {n.document_id for n in lineage.nodes} == {"doc-a", "doc-b", "doc-c"}
    status_by_id = {n.document_id: n.status for n in lineage.nodes}
    assert status_by_id == {"doc-a": "superseded", "doc-b": "superseded", "doc-c": "active"}
    assert len(lineage.edges) == 2
    edge_pairs = {
        (e.source_document_id, e.target_document_id, e.relationship_type) for e in lineage.edges
    }
    assert edge_pairs == {("doc-b", "doc-a", "SUPERSEDES"), ("doc-c", "doc-b", "SUPERSEDES")}


@pytest.mark.asyncio
async def test_resolve_document_lineage_from_middle_of_chain_finds_full_graph(
    neo4j_driver, async_neo4j_driver
):
    _seed_document(neo4j_driver, "doc-x", "Original circular")
    _seed_document(neo4j_driver, "doc-y", "Amending circular")
    _seed_document(neo4j_driver, "doc-z", "Current consolidated publication")
    _seed_edge(neo4j_driver, "doc-y", "doc-x", "WITHDRAWS", 0.9)
    _seed_edge(neo4j_driver, "doc-z", "doc-y", "SUPERSEDES", 0.8)

    lineage = await resolve_document_lineage(async_neo4j_driver, "doc-y")

    assert {n.document_id for n in lineage.nodes} == {"doc-x", "doc-y", "doc-z"}


@pytest.mark.asyncio
async def test_resolve_document_lineage_ignores_amends_edges(neo4j_driver, async_neo4j_driver):
    _seed_document(neo4j_driver, "doc-p", "Base circular")
    _seed_document(neo4j_driver, "doc-q", "Clarifying circular")
    _seed_edge(neo4j_driver, "doc-q", "doc-p", "AMENDS", 0.8)

    lineage = await resolve_document_lineage(async_neo4j_driver, "doc-p")

    assert [n.document_id for n in lineage.nodes] == ["doc-p"]
    assert lineage.edges == []
