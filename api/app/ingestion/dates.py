import re
from datetime import date, datetime

from app.ingestion.clauses import ClauseRecord

_DATE_FORMATS = ("%B %d, %Y", "%b %d, %Y")

# "with effect from"/"w.e.f." is the one clean, repeated temporal cue found in
# both real fixtures (api/tests/fixtures/): a clause stating the date a
# specific provision within it took effect, distinct from the containing
# document's own publication_date. PDF text extraction sometimes wraps a date
# across a line break ("with effect from December\n1, 2016"), so each
# component is separated by \s+ rather than a literal space.
_EFFECTIVE_FROM_CUE_RE = re.compile(
    r"(?:with effect from|w\.e\.f\.?)\s+(?P<date>[A-Za-z]+\.?\s+\d{1,2},?\s+\d{4})",
    re.I,
)


def parse_date(text: str | None) -> date | None:
    if not text:
        return None
    normalized = re.sub(r"\s+", " ", text).strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(normalized, fmt).date()
        except ValueError:
            continue
    return None


def extract_effective_from(clauses: list[ClauseRecord]) -> dict[str, date]:
    """Maps clause_id -> the date a clause's own text says it took effect, for
    clauses containing an explicit "with effect from"/"w.e.f." cue. Absent for
    every other clause; Stage 3 temporal validation (PRD S22) falls back to
    the containing document's publication_date in that case (see
    app/retrieval/vector_search.py)."""
    found: dict[str, date] = {}
    for clause in clauses:
        match = _EFFECTIVE_FROM_CUE_RE.search(clause.text)
        if match is None:
            continue
        parsed = parse_date(match.group("date"))
        if parsed is not None:
            found[clause.clause_id] = parsed
    return found
