from dataclasses import dataclass
from typing import Literal

from neo4j import AsyncDriver

# Same scope as resolve_supersession (app/retrieval/supersession.py): SUPERSEDES
# and WITHDRAWS are the only Document-level relationship types that retire a
# target outright. AMENDS/CLARIFIES/CONSOLIDATES leave their target current or
# are ambiguous about it (DATA_MODEL.md §2.2), so including them here would
# pull unrelated still-active documents into what PRD §39 frames as a
# supersession/amendment *chain* culminating in one current provision.
_NEIGHBORS_QUERY = """
UNWIND $document_ids AS did
MATCH (d:Document {document_id: did})-[rel:SUPERSEDES|WITHDRAWS]->(target:Document)
RETURN did AS source_document_id, target.document_id AS target_document_id,
       type(rel) AS relationship_type, rel.confidence AS confidence
UNION
UNWIND $document_ids AS did
MATCH (source:Document)-[rel:SUPERSEDES|WITHDRAWS]->(d:Document {document_id: did})
RETURN source.document_id AS source_document_id, did AS target_document_id,
       type(rel) AS relationship_type, rel.confidence AS confidence
"""

_DOCUMENT_METADATA_QUERY = """
UNWIND $document_ids AS did
MATCH (r:Regulator)-[:ISSUES]->(d:Document {document_id: did})
RETURN d.document_id AS document_id, d.title AS title, r.name AS regulator,
       d.reference_number AS reference_number, d.document_type AS document_type
"""

# Real supersession chains in the corpus are a handful of hops at most; this
# caps the BFS purely as a defensive bound against a pathological/cyclic graph,
# not a limit expected to be hit in practice.
_MAX_HOPS = 50


@dataclass
class LineageNode:
    document_id: str
    document_title: str
    regulator: str
    reference_number: str | None
    document_type: str
    status: Literal["active", "superseded"]


@dataclass
class LineageEdge:
    source_document_id: str
    target_document_id: str
    relationship_type: Literal["SUPERSEDES", "WITHDRAWS"]
    confidence: float


@dataclass
class LineageGraph:
    nodes: list[LineageNode]
    edges: list[LineageEdge]


async def resolve_document_lineage(driver: AsyncDriver, document_id: str) -> LineageGraph:
    """PRD §39 (Regulatory Lineage API): the connected component of Documents
    reachable from document_id by following SUPERSEDES/WITHDRAWS edges in
    either direction, returned as a graph rather than a flat list since the
    chain can branch (one provision amended by more than one later document).

    Caller is responsible for confirming document_id itself exists (the
    Document read API already does this against Postgres, PRD §37); a
    document with no SUPERSEDES/WITHDRAWS edges at all still resolves to a
    single-node graph rather than an error.
    """
    visited = {document_id}
    frontier = {document_id}
    edges: dict[tuple[str, str, Literal["SUPERSEDES", "WITHDRAWS"]], float] = {}

    async with driver.session() as session:
        for _ in range(_MAX_HOPS):
            if not frontier:
                break
            result = await session.run(_NEIGHBORS_QUERY, document_ids=sorted(frontier))
            records = [record async for record in result]

            next_frontier: set[str] = set()
            for record in records:
                key = (
                    record["source_document_id"],
                    record["target_document_id"],
                    record["relationship_type"],
                )
                edges[key] = float(record["confidence"])
                for neighbor in (record["source_document_id"], record["target_document_id"]):
                    if neighbor not in visited:
                        visited.add(neighbor)
                        next_frontier.add(neighbor)
            frontier = next_frontier

        metadata_result = await session.run(_DOCUMENT_METADATA_QUERY, document_ids=sorted(visited))
        metadata_records = [record async for record in metadata_result]

    superseded_targets = {target for _, target, _ in edges}

    nodes = [
        LineageNode(
            document_id=record["document_id"],
            document_title=record["title"],
            regulator=record["regulator"],
            reference_number=record["reference_number"],
            document_type=record["document_type"],
            status="superseded" if record["document_id"] in superseded_targets else "active",
        )
        for record in metadata_records
    ]
    lineage_edges = [
        LineageEdge(
            source_document_id=source,
            target_document_id=target,
            relationship_type=relationship_type,
            confidence=confidence,
        )
        for (source, target, relationship_type), confidence in edges.items()
    ]

    return LineageGraph(nodes=nodes, edges=lineage_edges)
