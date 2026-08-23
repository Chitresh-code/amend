from pydantic import BaseModel

from app.agents.diff_agent import ChangeType


class ClauseSnapshotResponse(BaseModel):
    clause_id: str
    clause_number: str
    heading: str | None
    text: str
    page_number: int | None


class ModifiedClauseResponse(BaseModel):
    clause_number: str
    source: ClauseSnapshotResponse
    target: ClauseSnapshotResponse


class RenumberedClauseResponse(BaseModel):
    source: ClauseSnapshotResponse
    target: ClauseSnapshotResponse


class SemanticChangeResponse(BaseModel):
    clause_number: str
    source_clause_id: str
    target_clause_id: str
    change_type: ChangeType
    description: str


class DiffResponse(BaseModel):
    source_document_id: str
    target_document_id: str
    added: list[ClauseSnapshotResponse]
    removed: list[ClauseSnapshotResponse]
    modified: list[ModifiedClauseResponse]
    renumbered: list[RenumberedClauseResponse]
    semantic_changes: list[SemanticChangeResponse]
