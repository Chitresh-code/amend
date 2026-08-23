from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from psycopg import AsyncConnection

from app.agents.query_agent import QueryIntent
from app.retrieval.graph_expansion import ReferencedClause
from app.retrieval.supersession import SupersessionNotice
from app.retrieval.vector_search import ClauseMatch


@dataclass
class DocumentMetadata:
    document_id: str
    title: str
    regulator: str
    reference_number: str | None
    publication_date: date | None
    source_url: str


@dataclass
class ClauseFields:
    effective_from: date | None
    page_number: int | None


@dataclass
class Evidence:
    clause_id: str
    document_id: str
    clause_number: str
    heading: str | None
    text: str
    effective_from: date | None
    page_number: int | None
    source: Literal["vector", "graph_reference"]
    vector_score: float | None
    graph_confidence: float | None
    superseded_by: list[SupersessionNotice] = field(default_factory=list)
    score: float = 0.0

    @property
    def status(self) -> Literal["active", "superseded"]:
        return "superseded" if self.superseded_by else "active"


async def load_clause_fields(
    conn: AsyncConnection, clause_ids: list[str]
) -> dict[str, ClauseFields]:
    if not clause_ids:
        return {}
    rows = await (
        await conn.execute(
            "SELECT clause_id, effective_from, page_number FROM clauses WHERE clause_id = ANY(%s)",
            (clause_ids,),
        )
    ).fetchall()
    return {
        clause_id: ClauseFields(effective_from=effective_from, page_number=page_number)
        for clause_id, effective_from, page_number in rows
    }


async def load_document_metadata(
    conn: AsyncConnection, document_ids: list[str]
) -> dict[str, DocumentMetadata]:
    if not document_ids:
        return {}
    rows = await (
        await conn.execute(
            "SELECT document_id, title, regulator, reference_number, publication_date, source_url "
            "FROM documents WHERE document_id = ANY(%s)",
            (document_ids,),
        )
    ).fetchall()
    return {
        document_id: DocumentMetadata(
            document_id=document_id,
            title=title,
            regulator=regulator,
            reference_number=reference_number,
            publication_date=publication_date,
            source_url=source_url,
        )
        for document_id, title, regulator, reference_number, publication_date, source_url in rows
    }


def assemble_evidence(
    vector_matches: list[ClauseMatch],
    referenced_clauses: list[ReferencedClause],
    clause_fields: dict[str, ClauseFields],
    supersession_by_document: dict[str, list[SupersessionNotice]],
) -> list[Evidence]:
    """PRD §20/§21: merges Stage 1 vector candidates with Stage 2 graph-
    referenced clauses into one evidence set for Stage 5 reranking. A clause
    reached both ways keeps its vector-sourced entry (the stronger, directly
    comparable signal), matching the precedent already set by
    graph_expansion.expand_candidates itself excluding candidates already in
    the Stage 1 set.
    """
    evidence: dict[str, Evidence] = {}
    for match in vector_matches:
        fields = clause_fields.get(match.clause_id, ClauseFields(None, None))
        evidence[match.clause_id] = Evidence(
            clause_id=match.clause_id,
            document_id=match.document_id,
            clause_number=match.clause_number,
            heading=match.heading,
            text=match.text,
            effective_from=fields.effective_from,
            page_number=fields.page_number,
            source="vector",
            vector_score=match.score,
            graph_confidence=None,
            superseded_by=supersession_by_document.get(match.document_id, []),
        )
    for ref in referenced_clauses:
        if ref.clause_id in evidence:
            continue
        fields = clause_fields.get(ref.clause_id, ClauseFields(None, None))
        evidence[ref.clause_id] = Evidence(
            clause_id=ref.clause_id,
            document_id=ref.document_id,
            clause_number=ref.clause_number,
            heading=ref.heading,
            text=ref.text,
            effective_from=fields.effective_from,
            page_number=fields.page_number,
            source="graph_reference",
            vector_score=None,
            graph_confidence=ref.confidence,
            superseded_by=supersession_by_document.get(ref.document_id, []),
        )
    return list(evidence.values())


def _semantic_similarity(item: Evidence) -> float:
    # e.embedding <=> query is pgvector cosine distance (0 = identical
    # direction), so similarity is the complement, clamped since distance can
    # exceed 1.0 for dissimilar vectors.
    if item.vector_score is None:
        return 0.0
    return max(0.0, min(1.0, 1.0 - item.vector_score))


def _graph_relevance(item: Evidence) -> float:
    return item.graph_confidence or 0.0


def _entity_match(item: Evidence, intent: QueryIntent) -> float:
    haystack = f"{item.heading or ''} {item.text}".lower()
    return 1.0 if any(entity.lower() in haystack for entity in intent.entities) else 0.0


def temporal_validity_component(item: Evidence) -> float:
    # An explicit clause-level effective_from cue is stronger temporal
    # grounding than falling back to the document's publication_date
    # (vector_search.py's COALESCE); see PRD §24's own "initial hypotheses"
    # disclaimer for why this isn't a more precisely justified constant.
    # Reused by run_query.py for the response-level confidence.temporal_validity
    # dimension (PRD §35), not just Stage 5 reranking.
    return 1.0 if item.effective_from is not None else 0.75


def _lineage_relevance(item: Evidence) -> float:
    return 0.5 if item.superseded_by else 1.0


# PRD §24 lists "source authority" as a scoring component but defines no
# per-source ranking, and Amend's corpus today is entirely first-party
# RBI/SEBI publications with no secondary/tertiary sources to rank against.
_SOURCE_AUTHORITY = 1.0


def rerank_evidence(evidence: list[Evidence], intent: QueryIntent) -> list[Evidence]:
    """PRD §24 (Stage 5), the PRD's own illustrative weighted formula applied
    literally. `concept_match` and `explicit_reference_strength` are listed
    among §24's *possible* components but are not part of the illustrative
    formula itself, so they are not scored here. Weights are explicitly
    marked in the PRD as "initial hypotheses... evaluated empirically", not
    tuned production values.
    """
    for item in evidence:
        item.score = (
            0.35 * _semantic_similarity(item)
            + 0.20 * _graph_relevance(item)
            + 0.15 * _entity_match(item, intent)
            + 0.15 * temporal_validity_component(item)
            + 0.10 * _lineage_relevance(item)
            + 0.05 * _SOURCE_AUTHORITY
        )
    return sorted(evidence, key=lambda e: e.score, reverse=True)
