from dataclasses import dataclass
from typing import Literal

from neo4j import AsyncDriver

_CLAUSE_REFERENCE_QUERY = """
MATCH (c:Clause {clause_id: $clause_id})-[rel:REFERENCES]->(target:Clause)
RETURN 'outgoing' AS direction, target.clause_id AS related_clause_id,
       target.clause_number AS related_clause_number, rel.confidence AS confidence
UNION
MATCH (source:Clause)-[rel:REFERENCES]->(c:Clause {clause_id: $clause_id})
RETURN 'incoming' AS direction, source.clause_id AS related_clause_id,
       source.clause_number AS related_clause_number, rel.confidence AS confidence
"""


@dataclass
class ClauseReferenceLink:
    direction: Literal["outgoing", "incoming"]
    related_clause_id: str
    related_clause_number: str
    confidence: float


async def get_clause_references(driver: AsyncDriver, clause_id: str) -> list[ClauseReferenceLink]:
    """PRD §38 (Clause API): the graph relationships directly touching this clause.

    §38's illustrative example shows a SUPERSEDES entry with a target_clause_id,
    but clause-level supersession (SUPERSEDES_CLAUSE) remains unimplemented for
    the same lack-of-real-fixture-signal reason established in PR #13/#16/#17
    (DATA_MODEL.md §2.2). REFERENCES is the only clause-level relationship type
    ingestion actually writes, so this surfaces that instead. The document-level
    supersession signal is a separate concern, exposed on the response's own
    `status`/`superseded_by` fields via resolve_supersession, not this function.
    """
    async with driver.session() as session:
        result = await session.run(_CLAUSE_REFERENCE_QUERY, clause_id=clause_id)
        records = [record async for record in result]

    return [
        ClauseReferenceLink(
            direction=record["direction"],
            related_clause_id=record["related_clause_id"],
            related_clause_number=record["related_clause_number"],
            confidence=float(record["confidence"]),
        )
        for record in records
    ]
