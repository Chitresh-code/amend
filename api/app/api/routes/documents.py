from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from psycopg import AsyncConnection

from app.api.dependencies import AuthenticatedCaller, get_current_caller
from app.db import get_connection
from app.graph.db import get_async_driver
from app.retrieval.lineage import resolve_document_lineage
from app.retrieval.supersession import resolve_supersession
from app.schemas.documents import ClauseNode, DocumentResponse
from app.schemas.lineage import LineageEdge, LineageNode, LineageResponse
from app.schemas.search import SupersessionNotice

router = APIRouter(prefix="/v1/documents", tags=["documents"])

_ClauseRow = tuple[str, str | None, str, str | None, str, int | None, date | None, date | None]


def _build_clause_tree(rows: list[_ClauseRow]) -> list[ClauseNode]:
    nodes: dict[str, ClauseNode] = {
        row[0]: ClauseNode(
            clause_id=row[0],
            clause_number=row[2],
            heading=row[3],
            text=row[4],
            page_number=row[5],
            effective_from=row[6],
            effective_until=row[7],
        )
        for row in rows
    }
    roots: list[ClauseNode] = []
    for row in rows:
        clause_id, parent_clause_id = row[0], row[1]
        if parent_clause_id is not None and parent_clause_id in nodes:
            nodes[parent_clause_id].children.append(nodes[clause_id])
        else:
            roots.append(nodes[clause_id])
    return roots


@router.get("/{document_id}", response_model=DocumentResponse)
async def get_document(
    document_id: str,
    _: AuthenticatedCaller = Depends(get_current_caller),
    conn: AsyncConnection = Depends(get_connection),
) -> DocumentResponse:
    doc_row = await (
        await conn.execute(
            "SELECT document_id, regulator, document_type, title, reference_number, "
            "publication_date, effective_date, source_url "
            "FROM documents WHERE document_id = %s",
            (document_id,),
        )
    ).fetchone()
    if doc_row is None:
        raise HTTPException(status_code=404, detail="Document not found")

    clause_rows = await (
        await conn.execute(
            "SELECT clause_id, parent_clause_id, clause_number, heading, text, "
            "page_number, effective_from, effective_until "
            "FROM clauses WHERE document_id = %s ORDER BY clause_id",
            (document_id,),
        )
    ).fetchall()

    supersession_by_document = await resolve_supersession(get_async_driver(), [document_id])
    notices = supersession_by_document.get(document_id, [])

    return DocumentResponse(
        document_id=doc_row[0],
        regulator=doc_row[1],
        document_type=doc_row[2],
        title=doc_row[3],
        reference_number=doc_row[4],
        publication_date=doc_row[5],
        effective_date=doc_row[6],
        status="superseded" if notices else "active",
        source_url=doc_row[7],
        superseded_by=[
            SupersessionNotice(
                relationship_type=n.relationship_type,
                related_document_id=n.related_document_id,
                related_document_title=n.related_document_title,
                confidence=n.confidence,
            )
            for n in notices
        ],
        clauses=_build_clause_tree(clause_rows),
    )


@router.get("/{document_id}/lineage", response_model=LineageResponse)
async def get_document_lineage(
    document_id: str,
    _: AuthenticatedCaller = Depends(get_current_caller),
    conn: AsyncConnection = Depends(get_connection),
) -> LineageResponse:
    exists = await (
        await conn.execute("SELECT 1 FROM documents WHERE document_id = %s", (document_id,))
    ).fetchone()
    if exists is None:
        raise HTTPException(status_code=404, detail="Document not found")

    lineage = await resolve_document_lineage(get_async_driver(), document_id)

    return LineageResponse(
        nodes=[
            LineageNode(
                document_id=n.document_id,
                document_title=n.document_title,
                regulator=n.regulator,
                reference_number=n.reference_number,
                document_type=n.document_type,
                status=n.status,
            )
            for n in lineage.nodes
        ],
        edges=[
            LineageEdge(
                source_document_id=e.source_document_id,
                target_document_id=e.target_document_id,
                relationship_type=e.relationship_type,
                confidence=e.confidence,
            )
            for e in lineage.edges
        ],
    )
