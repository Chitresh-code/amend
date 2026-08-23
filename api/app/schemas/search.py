from datetime import date
from typing import Literal

from pydantic import BaseModel, Field


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=20, ge=1, le=50)
    regulator: Literal["RBI", "SEBI"] | None = None
    document_type: str | None = None
    embedding_model_id: str | None = None
    expand_graph: bool = False
    as_of_date: date | None = None
    resolve_supersession: bool = False


class SupersessionNotice(BaseModel):
    relationship_type: Literal["SUPERSEDES", "WITHDRAWS"]
    related_document_id: str
    related_document_title: str
    confidence: float


class ClauseSearchResult(BaseModel):
    clause_id: str
    document_id: str
    clause_number: str
    heading: str | None
    text: str
    # For source="vector", cosine distance (lower is closer). For
    # source="graph_reference", the REFERENCES edge confidence (higher is
    # stronger) - a different scale, not directly comparable to a vector
    # result's score. Graph-referenced results are always ordered after every
    # vector result; combining the two into one ranking is PRD §24 (Stage 5,
    # evidence reranking), not this endpoint.
    score: float
    source: Literal["vector", "graph_reference"] = "vector"
    referenced_from: str | None = None
    # Always empty unless resolve_supersession is true (PRD §23, Stage 4).
    # Non-empty means this result's own document has been superseded or
    # withdrawn by another document - it is historical, not current - but it
    # is still returned rather than dropped; see resolve_supersession's
    # docstring for why.
    superseded_by: list[SupersessionNotice] = Field(default_factory=list)


class DocumentRelationship(BaseModel):
    document_id: str
    relationship_type: Literal["AMENDS", "SUPERSEDES", "CLARIFIES", "CONSOLIDATES", "WITHDRAWS"]
    direction: Literal["outgoing", "incoming"]
    related_document_id: str
    related_document_title: str
    confidence: float


class SearchResponse(BaseModel):
    embedding_model_id: str
    results: list[ClauseSearchResult]
    document_relationships: list[DocumentRelationship] = Field(default_factory=list)
