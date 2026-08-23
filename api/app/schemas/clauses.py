from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.search import SupersessionNotice


class ClauseReference(BaseModel):
    direction: Literal["outgoing", "incoming"]
    related_clause_id: str
    related_clause_number: str
    confidence: float


class ClauseResponse(BaseModel):
    document_id: str
    document_title: str
    regulator: str
    reference_number: str | None
    publication_date: date | None
    clause_id: str
    clause_number: str
    clause_text: str
    # Same resolution as DocumentResponse.status: whether this clause's
    # document has an incoming SUPERSEDES/WITHDRAWS edge, not the
    # clauses.status column (always "active" at ingestion time).
    status: Literal["active", "superseded"]
    page_number: int | None
    source_url: str
    superseded_by: list[SupersessionNotice] = Field(default_factory=list)
    # PRD §38's illustrative example shows a clause-level SUPERSEDES
    # relationship with a target_clause_id; SUPERSEDES_CLAUSE remains
    # unimplemented (DATA_MODEL.md §2.2, same finding as PR #13/#16/#17).
    # This lists REFERENCES edges instead, the only clause-level relationship
    # type ingestion actually writes.
    references: list[ClauseReference] = Field(default_factory=list)
