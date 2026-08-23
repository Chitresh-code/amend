from dataclasses import dataclass
from typing import Literal

from neo4j import AsyncDriver

from app.graph.types import RelationshipType
from app.retrieval.vector_search import ClauseMatch

# One direction per branch keeps each half a plain pattern match with no
# OPTIONAL MATCH/null handling: a UNION row exists only where the edge does.
_CLAUSE_REFERENCE_QUERY = """
UNWIND $clause_ids AS cid
MATCH (c:Clause {clause_id: cid})-[rel:REFERENCES]->(target:Clause)
RETURN cid AS from_clause_id, 'outgoing' AS direction, target.clause_id AS clause_id,
       target.document_id AS document_id, target.clause_number AS clause_number,
       target.heading AS heading, target.text AS text, rel.confidence AS confidence
UNION
UNWIND $clause_ids AS cid
MATCH (source:Clause)-[rel:REFERENCES]->(c:Clause {clause_id: cid})
RETURN cid AS from_clause_id, 'incoming' AS direction, source.clause_id AS clause_id,
       source.document_id AS document_id, source.clause_number AS clause_number,
       source.heading AS heading, source.text AS text, rel.confidence AS confidence
"""

# DATA_MODEL.md §2.2: AMENDS/SUPERSEDES/CLARIFIES/CONSOLIDATES/WITHDRAWS are
# the only implemented Document-level relationship types.
_DOCUMENT_RELATIONSHIP_QUERY = """
UNWIND $document_ids AS did
MATCH (d:Document {document_id: did})
      -[rel:AMENDS|SUPERSEDES|CLARIFIES|CONSOLIDATES|WITHDRAWS]->(target:Document)
RETURN did AS from_document_id, 'outgoing' AS direction, type(rel) AS relationship_type,
       target.document_id AS related_document_id, target.title AS related_document_title,
       rel.confidence AS confidence
UNION
UNWIND $document_ids AS did
MATCH (source:Document)
      -[rel:AMENDS|SUPERSEDES|CLARIFIES|CONSOLIDATES|WITHDRAWS]->(d:Document {document_id: did})
RETURN did AS from_document_id, 'incoming' AS direction, type(rel) AS relationship_type,
       source.document_id AS related_document_id, source.title AS related_document_title,
       rel.confidence AS confidence
"""


@dataclass
class ReferencedClause:
    from_clause_id: str
    direction: Literal["outgoing", "incoming"]
    clause_id: str
    document_id: str
    clause_number: str
    heading: str | None
    text: str
    confidence: float


@dataclass
class DocumentRelation:
    from_document_id: str
    direction: Literal["outgoing", "incoming"]
    relationship_type: RelationshipType
    related_document_id: str
    related_document_title: str
    confidence: float


@dataclass
class GraphExpansion:
    referenced_clauses: list[ReferencedClause]
    document_relations: list[DocumentRelation]


async def expand_candidates(driver: AsyncDriver, candidates: list[ClauseMatch]) -> GraphExpansion:
    """PRD §21 (Stage 2 - Graph Expansion): for the Stage 1 vector candidates,
    surface directly connected graph context - clauses they explicitly cite via
    REFERENCES, and Document-level relationships (AMENDS, SUPERSEDES, CLARIFIES,
    CONSOLIDATES, WITHDRAWS) touching their documents. Combining these into a
    single ranked evidence set is Stage 5 (§24, evidence reranking); this stage
    only discovers and returns them.
    """
    if not candidates:
        return GraphExpansion(referenced_clauses=[], document_relations=[])

    candidate_clause_ids = {c.clause_id for c in candidates}
    clause_ids = sorted(candidate_clause_ids)
    document_ids = sorted({c.document_id for c in candidates})

    async with driver.session() as session:
        clause_result = await session.run(_CLAUSE_REFERENCE_QUERY, clause_ids=clause_ids)
        clause_records = [record async for record in clause_result]

        document_result = await session.run(_DOCUMENT_RELATIONSHIP_QUERY, document_ids=document_ids)
        document_records = [record async for record in document_result]

    # A clause can be reached via REFERENCES from more than one candidate;
    # keep the highest-confidence occurrence rather than listing duplicates.
    referenced_by_id: dict[str, ReferencedClause] = {}
    for record in clause_records:
        if record["clause_id"] in candidate_clause_ids:
            continue
        referenced = ReferencedClause(
            from_clause_id=record["from_clause_id"],
            direction=record["direction"],
            clause_id=record["clause_id"],
            document_id=record["document_id"],
            clause_number=record["clause_number"],
            heading=record["heading"],
            text=record["text"],
            confidence=float(record["confidence"]),
        )
        existing = referenced_by_id.get(referenced.clause_id)
        if existing is None or referenced.confidence > existing.confidence:
            referenced_by_id[referenced.clause_id] = referenced

    referenced_clauses = sorted(referenced_by_id.values(), key=lambda r: r.confidence, reverse=True)

    document_relations = [
        DocumentRelation(
            from_document_id=record["from_document_id"],
            direction=record["direction"],
            relationship_type=record["relationship_type"],
            related_document_id=record["related_document_id"],
            related_document_title=record["related_document_title"],
            confidence=float(record["confidence"]),
        )
        for record in document_records
    ]

    return GraphExpansion(
        referenced_clauses=referenced_clauses, document_relations=document_relations
    )
