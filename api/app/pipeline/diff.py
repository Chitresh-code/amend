from dataclasses import dataclass

from psycopg import AsyncConnection

from app.agents.diff_agent import ChangeClassification, ChangeType


@dataclass
class ClauseSnapshot:
    clause_id: str
    clause_number: str
    heading: str | None
    text: str
    page_number: int | None


@dataclass
class AddedClause:
    clause: ClauseSnapshot


@dataclass
class RemovedClause:
    clause: ClauseSnapshot


@dataclass
class ModifiedClause:
    clause_number: str
    source: ClauseSnapshot
    target: ClauseSnapshot


@dataclass
class RenumberedClause:
    source: ClauseSnapshot
    target: ClauseSnapshot


@dataclass
class SemanticChange:
    clause_number: str
    source_clause_id: str
    target_clause_id: str
    change_type: ChangeType
    description: str


@dataclass
class DiffAlignment:
    added: list[AddedClause]
    removed: list[RemovedClause]
    modified: list[ModifiedClause]
    renumbered: list[RenumberedClause]


async def load_clause_snapshots(conn: AsyncConnection, document_id: str) -> list[ClauseSnapshot]:
    rows = await (
        await conn.execute(
            "SELECT clause_id, clause_number, heading, text, page_number "
            "FROM clauses WHERE document_id = %s ORDER BY clause_id",
            (document_id,),
        )
    ).fetchall()
    return [
        ClauseSnapshot(
            clause_id=clause_id,
            clause_number=clause_number,
            heading=heading,
            text=text,
            page_number=page_number,
        )
        for clause_id, clause_number, heading, text, page_number in rows
    ]


def _normalize(text: str) -> str:
    return " ".join(text.split())


def align_clauses(
    source_clauses: list[ClauseSnapshot], target_clauses: list[ClauseSnapshot]
) -> DiffAlignment:
    """PRD §29/§30, ADR 0006: deterministic alignment by `clause_number`
    (stable and unique within a document - app/ingestion/references.py's
    `by_number` map already relies on this). A clause present on both sides
    with identical normalized text is unchanged and omitted entirely;
    different text under the same number is "modified". A clause_number
    unique to one side is paired into "renumbered" only on an exact
    normalized-text match against an otherwise-unmatched clause on the other
    side - a fuzzy similarity cutoff would be an invented parameter with no
    fixture signal to calibrate it (ADR 0006), so a near-miss is reported as
    remove+add rather than a guessed rename.
    """
    source_by_number = {c.clause_number: c for c in source_clauses}
    target_by_number = {c.clause_number: c for c in target_clauses}
    common_numbers = {n for n in source_by_number if n in target_by_number}

    modified = [
        ModifiedClause(
            clause_number=c.clause_number,
            source=source_by_number[c.clause_number],
            target=target_by_number[c.clause_number],
        )
        for c in source_clauses
        if c.clause_number in common_numbers
        and _normalize(source_by_number[c.clause_number].text)
        != _normalize(target_by_number[c.clause_number].text)
    ]

    source_only = [c for c in source_clauses if c.clause_number not in common_numbers]
    target_only = [c for c in target_clauses if c.clause_number not in common_numbers]

    target_only_by_text: dict[str, list[ClauseSnapshot]] = {}
    for clause in target_only:
        target_only_by_text.setdefault(_normalize(clause.text), []).append(clause)

    renumbered: list[RenumberedClause] = []
    matched_target_numbers: set[str] = set()
    for source_clause in source_only:
        candidates = [
            c
            for c in target_only_by_text.get(_normalize(source_clause.text), [])
            if c.clause_number not in matched_target_numbers
        ]
        if candidates:
            target_clause = candidates[0]
            renumbered.append(RenumberedClause(source=source_clause, target=target_clause))
            matched_target_numbers.add(target_clause.clause_number)

    renumbered_source_numbers = {r.source.clause_number for r in renumbered}
    removed = [
        RemovedClause(clause=c)
        for c in source_only
        if c.clause_number not in renumbered_source_numbers
    ]
    added = [
        AddedClause(clause=c) for c in target_only if c.clause_number not in matched_target_numbers
    ]

    return DiffAlignment(added=added, removed=removed, modified=modified, renumbered=renumbered)


def resolve_semantic_changes(
    modified: list[ModifiedClause], classifications: list[ChangeClassification]
) -> list[SemanticChange]:
    """ADR 0006: a modified clause only gets the model's classification if the
    response actually names that clause's clause_number; otherwise it falls
    back to potential_semantic_change with a fixed description. The same
    evidence-before-generation discipline app/pipeline/citations.py applies to
    POST /v1/query's citations, so the result always has exactly one entry
    per modified clause regardless of what the model returned.
    """
    by_number = {c.clause_number: c for c in classifications}
    result: list[SemanticChange] = []
    for item in modified:
        classification = by_number.get(item.clause_number)
        if classification is None:
            change_type: ChangeType = "potential_semantic_change"
            description = "Automatic classification unavailable for this change."
        else:
            change_type = classification.change_type
            description = classification.description
        result.append(
            SemanticChange(
                clause_number=item.clause_number,
                source_clause_id=item.source.clause_id,
                target_clause_id=item.target.clause_id,
                change_type=change_type,
                description=description,
            )
        )
    return result
