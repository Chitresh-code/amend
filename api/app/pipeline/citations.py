from dataclasses import dataclass
from datetime import date
from typing import Literal

from app.agents.answer_agent import CitationRef
from app.pipeline.evidence import DocumentMetadata, Evidence


@dataclass
class ValidatedCitation:
    document_id: str
    document_title: str
    regulator: str
    reference_number: str | None
    publication_date: date | None
    clause_id: str
    clause_number: str
    clause_text: str
    status: Literal["active", "superseded"]
    page: int | None
    source_url: str


@dataclass
class CitationValidationResult:
    valid: list[ValidatedCitation]
    rejected_count: int


def validate_citations(
    citations: list[CitationRef],
    evidence_by_clause_id: dict[str, Evidence],
    document_metadata: dict[str, DocumentMetadata],
) -> CitationValidationResult:
    """PRD §32. Checks 2 ("every citation resolves to a stored clause") and 3
    ("direct quotes match source text") are enforced directly against the
    evidence actually retrieved for this query. Check 5/6 (supersession was
    inspected, no known replacement ignored) is enforced as: a citation to a
    superseded clause is only kept if the answer also cites a clause from one
    of the documents that superseded it (PRD §31's citation object rule).
    Claim-level checks 1 and 4 (each material claim has evidence; temporal
    applicability of the specific claim) need claim extraction, which this
    first version of the query pipeline does not yet do - deferred, not
    fabricated.
    """
    cited_document_ids = {
        evidence_by_clause_id[c.clause_id].document_id
        for c in citations
        if c.clause_id in evidence_by_clause_id
    }

    valid: list[ValidatedCitation] = []
    rejected_count = 0
    for citation in citations:
        item = evidence_by_clause_id.get(citation.clause_id)
        if item is None:
            rejected_count += 1
            continue
        if citation.quoted_text not in item.text:
            rejected_count += 1
            continue

        if item.superseded_by:
            supersedes_ids = {n.related_document_id for n in item.superseded_by}
            if not supersedes_ids & cited_document_ids:
                rejected_count += 1
                continue

        document = document_metadata.get(item.document_id)
        if document is None:
            rejected_count += 1
            continue

        valid.append(
            ValidatedCitation(
                document_id=document.document_id,
                document_title=document.title,
                regulator=document.regulator,
                reference_number=document.reference_number,
                publication_date=document.publication_date,
                clause_id=item.clause_id,
                clause_number=item.clause_number,
                clause_text=item.text,
                status=item.status,
                page=item.page_number,
                source_url=document.source_url,
            )
        )

    return CitationValidationResult(valid=valid, rejected_count=rejected_count)
