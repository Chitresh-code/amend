from dataclasses import dataclass
from typing import Literal

from neo4j import AsyncDriver

# SUPERSEDES and WITHDRAWS are the two Document-level relationship types
# (DATA_MODEL.md S2.2) whose extraction cue phrases ("in supersession of" /
# "supersedes", "withdrawal of" / "hereby withdraw" - app/ingestion/
# references.py) indicate the target document has been fully retired. AMENDS
# ("in partial modification of") leaves the target current by definition, and
# CLARIFIES is purely supplementary. CONSOLIDATES is ambiguous - its cue
# ("incorporate the provisions of") does not establish whether the absorbed
# document is retired or still independently in force - and is excluded
# rather than guessed at.
_SUPERSESSION_QUERY = """
UNWIND $document_ids AS did
MATCH (source:Document)-[rel:SUPERSEDES|WITHDRAWS]->(d:Document {document_id: did})
RETURN did AS document_id, type(rel) AS relationship_type,
       source.document_id AS related_document_id, source.title AS related_document_title,
       rel.confidence AS confidence
"""


@dataclass
class SupersessionNotice:
    document_id: str
    relationship_type: Literal["SUPERSEDES", "WITHDRAWS"]
    related_document_id: str
    related_document_title: str
    confidence: float


async def resolve_supersession(
    driver: AsyncDriver, document_ids: list[str]
) -> dict[str, list[SupersessionNotice]]:
    """PRD S23 (Stage 4 - Supersession Resolution), scoped to the signal
    ingestion actually writes. S23 itself describes clause-level lineage
    traversal (AMENDS_CLAUSE / SUPERSEDES_CLAUSE edges), which remain
    unimplemented for lack of a real-fixture signal (DATA_MODEL.md S2.2, same
    finding as the REFERENCES and effective_from work). This resolves the
    coarser, currently-available signal instead: whether a candidate's
    containing Document has been superseded or withdrawn by another Document.

    Annotates rather than filters: PRD S23 itself states historical clauses
    "should remain available for regulatory history, version comparison, and
    historical queries", and this endpoint has no query-intent signal (that is
    S17/S18, part of the not-yet-built /v1/query) to decide when dropping a
    superseded result would be correct.
    """
    if not document_ids:
        return {}

    async with driver.session() as session:
        result = await session.run(_SUPERSESSION_QUERY, document_ids=sorted(set(document_ids)))
        records = [record async for record in result]

    by_document: dict[str, list[SupersessionNotice]] = {}
    for record in records:
        notice = SupersessionNotice(
            document_id=record["document_id"],
            relationship_type=record["relationship_type"],
            related_document_id=record["related_document_id"],
            related_document_title=record["related_document_title"],
            confidence=float(record["confidence"]),
        )
        by_document.setdefault(notice.document_id, []).append(notice)

    return by_document
