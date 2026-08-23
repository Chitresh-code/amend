from fastapi import APIRouter, Depends, HTTPException
from psycopg import AsyncConnection

from app.api.dependencies import AuthenticatedCaller, get_current_caller
from app.db import get_connection
from app.graph.db import get_async_driver
from app.retrieval.clause_relationships import get_clause_references
from app.retrieval.supersession import resolve_supersession
from app.schemas.clauses import ClauseReference, ClauseResponse
from app.schemas.search import SupersessionNotice

router = APIRouter(prefix="/v1/clauses", tags=["clauses"])


@router.get("/{clause_id}", response_model=ClauseResponse)
async def get_clause(
    clause_id: str,
    _: AuthenticatedCaller = Depends(get_current_caller),
    conn: AsyncConnection = Depends(get_connection),
) -> ClauseResponse:
    row = await (
        await conn.execute(
            "SELECT c.clause_id, c.clause_number, c.text, c.page_number, c.document_id, "
            "d.title, d.regulator, d.reference_number, d.publication_date, d.source_url "
            "FROM clauses c JOIN documents d ON d.document_id = c.document_id "
            "WHERE c.clause_id = %s",
            (clause_id,),
        )
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Clause not found")

    document_id = row[4]
    supersession_by_document = await resolve_supersession(get_async_driver(), [document_id])
    notices = supersession_by_document.get(document_id, [])
    references = await get_clause_references(get_async_driver(), clause_id)

    return ClauseResponse(
        document_id=document_id,
        document_title=row[5],
        regulator=row[6],
        reference_number=row[7],
        publication_date=row[8],
        clause_id=row[0],
        clause_number=row[1],
        clause_text=row[2],
        status="superseded" if notices else "active",
        page_number=row[3],
        source_url=row[9],
        superseded_by=[
            SupersessionNotice(
                relationship_type=n.relationship_type,
                related_document_id=n.related_document_id,
                related_document_title=n.related_document_title,
                confidence=n.confidence,
            )
            for n in notices
        ],
        references=[
            ClauseReference(
                direction=ref.direction,
                related_clause_id=ref.related_clause_id,
                related_clause_number=ref.related_clause_number,
                confidence=ref.confidence,
            )
            for ref in references
        ],
    )
