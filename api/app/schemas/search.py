from typing import Literal

from pydantic import BaseModel, Field


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=20, ge=1, le=50)
    regulator: Literal["RBI", "SEBI"] | None = None
    document_type: str | None = None
    embedding_model_id: str | None = None


class ClauseSearchResult(BaseModel):
    clause_id: str
    document_id: str
    clause_number: str
    heading: str | None
    text: str
    score: float


class SearchResponse(BaseModel):
    embedding_model_id: str
    results: list[ClauseSearchResult]
