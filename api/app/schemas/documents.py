from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.search import SupersessionNotice


class ClauseNode(BaseModel):
    clause_id: str
    clause_number: str
    heading: str | None
    text: str
    page_number: int | None
    effective_from: date | None
    effective_until: date | None
    children: list[ClauseNode] = Field(default_factory=list)


class DocumentResponse(BaseModel):
    document_id: str
    regulator: str
    document_type: str
    title: str
    reference_number: str | None
    publication_date: date | None
    effective_date: date | None
    # Not clauses.status/documents.status (always "active" at ingestion time) -
    # resolved the same way as POST /v1/search's resolve_supersession (PRD §23,
    # Stage 4): whether this document is the target of an incoming
    # SUPERSEDES/WITHDRAWS Document-level edge.
    status: Literal["active", "superseded"]
    source_url: str
    superseded_by: list[SupersessionNotice] = Field(default_factory=list)
    clauses: list[ClauseNode]
