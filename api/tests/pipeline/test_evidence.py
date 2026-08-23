from datetime import date

from app.agents.query_agent import QueryIntent
from app.pipeline.evidence import (
    ClauseFields,
    Evidence,
    assemble_evidence,
    rerank_evidence,
)
from app.retrieval.graph_expansion import ReferencedClause
from app.retrieval.supersession import SupersessionNotice
from app.retrieval.vector_search import ClauseMatch


def _vector_match(clause_id: str = "clause_a", document_id: str = "doc_a", score: float = 0.1):
    return ClauseMatch(
        clause_id=clause_id,
        document_id=document_id,
        clause_number="1",
        heading="Heading",
        text="Regulated entities must maintain records.",
        score=score,
    )


def _referenced(clause_id: str = "clause_b", document_id: str = "doc_b", confidence: float = 0.7):
    return ReferencedClause(
        from_clause_id="clause_a",
        direction="outgoing",
        clause_id=clause_id,
        document_id=document_id,
        clause_number="2",
        heading="Referenced heading",
        text="Referenced clause text.",
        confidence=confidence,
    )


def test_assemble_evidence_merges_vector_and_graph_sources():
    evidence = assemble_evidence(
        [_vector_match()], [_referenced()], clause_fields={}, supersession_by_document={}
    )

    by_id = {e.clause_id: e for e in evidence}
    assert by_id["clause_a"].source == "vector"
    assert by_id["clause_b"].source == "graph_reference"


def test_assemble_evidence_prefers_vector_entry_when_clause_reached_both_ways():
    match = _vector_match(clause_id="clause_a")
    referenced = _referenced(clause_id="clause_a")

    evidence = assemble_evidence(
        [match], [referenced], clause_fields={}, supersession_by_document={}
    )

    assert len(evidence) == 1
    assert evidence[0].source == "vector"


def test_assemble_evidence_attaches_temporal_and_supersession_fields():
    fields = {"clause_a": ClauseFields(effective_from=date(2022, 1, 1), page_number=4)}
    notices = {
        "doc_a": [SupersessionNotice("doc_a", "SUPERSEDES", "doc_new", "Newer circular", 0.9)]
    }

    evidence = assemble_evidence(
        [_vector_match()], [], clause_fields=fields, supersession_by_document=notices
    )

    assert evidence[0].effective_from == date(2022, 1, 1)
    assert evidence[0].page_number == 4
    assert evidence[0].status == "superseded"


def test_rerank_evidence_orders_by_computed_score():
    close = _vector_match(clause_id="close", score=0.05)
    far = _vector_match(clause_id="far", score=0.9)

    evidence = assemble_evidence([close, far], [], clause_fields={}, supersession_by_document={})
    ranked = rerank_evidence(evidence, QueryIntent(intent="CURRENT_REQUIREMENT"))

    assert [e.clause_id for e in ranked] == ["close", "far"]
    assert ranked[0].score > ranked[1].score


def _applicability_evidence() -> Evidence:
    return Evidence(
        clause_id="clause_a",
        document_id="doc_a",
        clause_number="1",
        heading=None,
        text="This provision applies to NBFCs operating in India.",
        effective_from=None,
        page_number=None,
        source="vector",
        vector_score=0.5,
        graph_confidence=None,
    )


def test_rerank_evidence_rewards_entity_match():
    intent_with_entity = QueryIntent(intent="APPLICABILITY", entities=["NBFC"])
    intent_without_entity = QueryIntent(intent="APPLICABILITY", entities=["cooperative bank"])

    with_match_score = rerank_evidence([_applicability_evidence()], intent_with_entity)[0].score
    without_match_score = rerank_evidence([_applicability_evidence()], intent_without_entity)[
        0
    ].score

    assert with_match_score > without_match_score


def test_rerank_evidence_rewards_graph_relevance_and_penalizes_supersession():
    active = Evidence(
        clause_id="active",
        document_id="doc_a",
        clause_number="1",
        heading=None,
        text="text",
        effective_from=None,
        page_number=None,
        source="graph_reference",
        vector_score=None,
        graph_confidence=0.9,
    )
    superseded = Evidence(
        clause_id="superseded",
        document_id="doc_b",
        clause_number="1",
        heading=None,
        text="text",
        effective_from=None,
        page_number=None,
        source="graph_reference",
        vector_score=None,
        graph_confidence=0.9,
        superseded_by=[SupersessionNotice("doc_b", "SUPERSEDES", "doc_new", "Newer", 0.9)],
    )

    intent = QueryIntent(intent="CURRENT_REQUIREMENT")
    ranked = rerank_evidence([superseded, active], intent)

    assert [e.clause_id for e in ranked] == ["active", "superseded"]
