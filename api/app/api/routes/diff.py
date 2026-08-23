from fastapi import APIRouter, Depends, HTTPException
from psycopg import AsyncConnection

from app.agents.credentials import CredentialNotConfiguredError, resolve_credential
from app.agents.diff_agent import ModifiedClausePair, classify_changes
from app.agents.models import build_model
from app.api.dependencies import AuthenticatedCaller, get_current_caller
from app.config import settings
from app.db import get_connection
from app.pipeline.diff import (
    ClauseSnapshot,
    DiffAlignment,
    SemanticChange,
    align_clauses,
    load_clause_snapshots,
    resolve_semantic_changes,
)
from app.schemas.diff import (
    ClauseSnapshotResponse,
    DiffResponse,
    ModifiedClauseResponse,
    RenumberedClauseResponse,
    SemanticChangeResponse,
)

router = APIRouter(prefix="/v1/documents", tags=["diff"])

MODEL_REQUIRED_ERROR = {
    "error": "model_required",
    "message": (
        "No model specified. Include `model_provider` and `model_id` query parameters, "
        "choosing from the credentials you have configured (see GET /v1/models)."
    ),
}


def _snapshot_response(clause: ClauseSnapshot) -> ClauseSnapshotResponse:
    return ClauseSnapshotResponse(
        clause_id=clause.clause_id,
        clause_number=clause.clause_number,
        heading=clause.heading,
        text=clause.text,
        page_number=clause.page_number,
    )


async def _require_document(conn: AsyncConnection, document_id: str) -> None:
    row = await (
        await conn.execute("SELECT 1 FROM documents WHERE document_id = %s", (document_id,))
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {document_id}")


def _to_response(
    source_id: str,
    target_id: str,
    alignment: DiffAlignment,
    semantic_changes: list[SemanticChange],
) -> DiffResponse:
    return DiffResponse(
        source_document_id=source_id,
        target_document_id=target_id,
        added=[_snapshot_response(a.clause) for a in alignment.added],
        removed=[_snapshot_response(r.clause) for r in alignment.removed],
        modified=[
            ModifiedClauseResponse(
                clause_number=m.clause_number,
                source=_snapshot_response(m.source),
                target=_snapshot_response(m.target),
            )
            for m in alignment.modified
        ],
        renumbered=[
            RenumberedClauseResponse(
                source=_snapshot_response(r.source), target=_snapshot_response(r.target)
            )
            for r in alignment.renumbered
        ],
        semantic_changes=[
            SemanticChangeResponse(
                clause_number=s.clause_number,
                source_clause_id=s.source_clause_id,
                target_clause_id=s.target_clause_id,
                change_type=s.change_type,
                description=s.description,
            )
            for s in semantic_changes
        ],
    )


@router.get("/{source_id}/diff/{target_id}", response_model=DiffResponse)
async def get_document_diff(
    source_id: str,
    target_id: str,
    model_provider: str | None = None,
    model_id: str | None = None,
    caller: AuthenticatedCaller = Depends(get_current_caller),
    conn: AsyncConnection = Depends(get_connection),
) -> DiffResponse:
    if model_provider is None or model_id is None:
        raise HTTPException(status_code=400, detail=MODEL_REQUIRED_ERROR)
    if model_provider not in settings.enabled_model_providers_list:
        raise HTTPException(status_code=400, detail=f"Unsupported provider: {model_provider}")

    # Existence checks are read-only and run before credential resolution or
    # build_model, which imports a provider SDK that may not be installed -
    # a request for two documents that don't exist must not surface as a
    # 500 masking a clean 404 (the same ordering bug fixed in POST /v1/query).
    await _require_document(conn, source_id)
    await _require_document(conn, target_id)

    try:
        credential = await resolve_credential(conn, caller.user_id, model_provider)
    except CredentialNotConfiguredError as exc:
        raise HTTPException(
            status_code=424,
            detail=f"No credential configured for {exc.provider}. Configure one via "
            "POST /v1/credentials.",
        ) from exc

    model = build_model(
        provider=model_provider,
        model_id=model_id,
        api_key=credential.api_key,
        base_url=credential.base_url,
    )

    source_clauses = await load_clause_snapshots(conn, source_id)
    target_clauses = await load_clause_snapshots(conn, target_id)
    alignment = align_clauses(source_clauses, target_clauses)

    pairs = [
        ModifiedClausePair(
            clause_number=m.clause_number,
            source_text=m.source.text,
            target_text=m.target.text,
        )
        for m in alignment.modified
    ]
    classifications = await classify_changes(model, pairs)
    semantic_changes = resolve_semantic_changes(alignment.modified, classifications)

    return _to_response(source_id, target_id, alignment, semantic_changes)
