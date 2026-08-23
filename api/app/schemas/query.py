from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class ModelSelection(BaseModel):
    provider: str
    model_id: str


class RetrievalOptions(BaseModel):
    embedding_model_id: str | None = None


class QueryRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    regulator: Literal["RBI", "SEBI"] | None = None
    as_of_date: date | None = None
    conversation_id: UUID | None = None
    # Optional at the schema level so a missing `model` produces PRD §70.1's
    # `model_required` error body rather than FastAPI's generic 422.
    model: ModelSelection | None = None
    retrieval: RetrievalOptions | None = None


class CitationResponse(BaseModel):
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


class DocumentSummaryResponse(BaseModel):
    document_id: str
    title: str
    regulator: str
    reference_number: str | None


class ConfidenceResponse(BaseModel):
    overall: float
    citation_coverage: float
    temporal_validity: float


class QueryResponse(BaseModel):
    answer: str
    citations: list[CitationResponse]
    applicable_documents: list[DocumentSummaryResponse]
    regulatory_history: list[DocumentSummaryResponse]
    # PRD §27/§28: contradiction detection is deferred (ADR 0005); always [].
    contradictions: list[dict[str, object]] = Field(default_factory=list)
    confidence: ConfidenceResponse
    conversation_id: str
