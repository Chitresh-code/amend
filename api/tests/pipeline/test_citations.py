from datetime import date

from app.agents.answer_agent import CitationRef
from app.pipeline.citations import validate_citations
from app.pipeline.evidence import DocumentMetadata, Evidence
from app.retrieval.supersession import SupersessionNotice


def _evidence(clause_id: str, document_id: str, text: str, superseded_by=None) -> Evidence:
    return Evidence(
        clause_id=clause_id,
        document_id=document_id,
        clause_number="1",
        heading=None,
        text=text,
        effective_from=None,
        page_number=5,
        source="vector",
        vector_score=0.1,
        graph_confidence=None,
        superseded_by=superseded_by or [],
    )


def _document(document_id: str, title: str = "Doc") -> DocumentMetadata:
    return DocumentMetadata(
        document_id=document_id,
        title=title,
        regulator="RBI",
        reference_number="RBI/1",
        publication_date=date(2023, 1, 1),
        source_url="https://rbi.org.in/x.pdf",
    )


def test_validate_citations_accepts_a_verbatim_quote_from_retrieved_evidence():
    evidence = _evidence("clause_a", "doc_a", "Entities must report within 15 days.")
    citations = [CitationRef(clause_id="clause_a", quoted_text="report within 15 days")]

    result = validate_citations(citations, {"clause_a": evidence}, {"doc_a": _document("doc_a")})

    assert len(result.valid) == 1
    assert result.valid[0].clause_id == "clause_a"
    assert result.rejected_count == 0


def test_validate_citations_rejects_a_clause_id_not_in_retrieved_evidence():
    citations = [CitationRef(clause_id="clause_ghost", quoted_text="anything")]

    result = validate_citations(citations, {}, {})

    assert result.valid == []
    assert result.rejected_count == 1


def test_validate_citations_rejects_a_quote_that_does_not_match_source_text():
    evidence = _evidence("clause_a", "doc_a", "Entities must report within 15 days.")
    citations = [CitationRef(clause_id="clause_a", quoted_text="report within 7 days")]

    result = validate_citations(citations, {"clause_a": evidence}, {"doc_a": _document("doc_a")})

    assert result.valid == []
    assert result.rejected_count == 1


def test_validate_citations_rejects_superseded_clause_without_its_replacement_cited():
    superseded_by = [SupersessionNotice("doc_a", "SUPERSEDES", "doc_new", "New circular", 0.9)]
    evidence = _evidence("clause_a", "doc_a", "Old rule text.", superseded_by=superseded_by)
    citations = [CitationRef(clause_id="clause_a", quoted_text="Old rule text")]

    result = validate_citations(citations, {"clause_a": evidence}, {"doc_a": _document("doc_a")})

    assert result.valid == []
    assert result.rejected_count == 1


def test_validate_citations_accepts_superseded_clause_when_replacement_also_cited():
    superseded_by = [SupersessionNotice("doc_a", "SUPERSEDES", "doc_new", "New circular", 0.9)]
    old = _evidence("clause_old", "doc_a", "Old rule text.", superseded_by=superseded_by)
    new = _evidence("clause_new", "doc_new", "New rule text.")
    citations = [
        CitationRef(clause_id="clause_old", quoted_text="Old rule text"),
        CitationRef(clause_id="clause_new", quoted_text="New rule text"),
    ]

    result = validate_citations(
        citations,
        {"clause_old": old, "clause_new": new},
        {"doc_a": _document("doc_a"), "doc_new": _document("doc_new")},
    )

    assert {c.clause_id for c in result.valid} == {"clause_old", "clause_new"}
    assert result.rejected_count == 0
    assert next(c for c in result.valid if c.clause_id == "clause_old").status == "superseded"
