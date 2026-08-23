from typing import Literal

from pydantic import BaseModel


class LineageNode(BaseModel):
    document_id: str
    document_title: str
    regulator: str
    reference_number: str | None
    document_type: str
    status: Literal["active", "superseded"]


class LineageEdge(BaseModel):
    source_document_id: str
    target_document_id: str
    relationship_type: Literal["SUPERSEDES", "WITHDRAWS"]
    confidence: float


class LineageResponse(BaseModel):
    nodes: list[LineageNode]
    edges: list[LineageEdge]
