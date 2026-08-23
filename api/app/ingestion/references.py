import re
from dataclasses import dataclass
from typing import Literal, cast

from app.ingestion.clauses import ClauseRecord
from app.ingestion.parser import ParsedPage

RelationshipType = Literal["AMENDS", "SUPERSEDES", "CLARIFIES", "CONSOLIDATES", "WITHDRAWS"]

_RELATIONSHIP_TYPES: frozenset[str] = frozenset(
    {"AMENDS", "SUPERSEDES", "CLARIFIES", "CONSOLIDATES", "WITHDRAWS"}
)

# Regulator reference numbers are heterogeneous across RBI/SEBI departments
# ("RBI/FED/2016-17/12", "HO/49/14/15(3)2026-CFD-POD1/I/16178/2026",
# "DBR.No.BP.BC.99/21.04.048/2019-20"): 2+ leading uppercase letters, then 2+
# "."/"/"-separated segments. This misses documents that cite a prior circular
# only by date or informal name, and can false-positive on other slash/dot-heavy
# uppercase tokens that aren't actually reference numbers - same kind of
# heuristic tradeoff as _HEADING_RE in clauses.py. Revisit once a full corpus
# run surfaces the real failure shapes.
_REFERENCE_NUMBER_RE = re.compile(r"\b[A-Z]{2,}(?:[./][A-Z0-9()-]+){2,}\b")

# (cue phrase regex, relationship type, confidence). Confidence values are
# heuristic constants chosen from the two real fixtures available at the time
# this was written, not a calibrated model - expect to revisit once ingestion
# runs against a fuller corpus.
_CUE_PATTERNS: tuple[tuple[re.Pattern[str], RelationshipType, float], ...] = (
    (re.compile(r"in supersession of|supersedes", re.I), "SUPERSEDES", 0.9),
    (re.compile(r"withdrawal of|hereby withdraw", re.I), "WITHDRAWS", 0.9),
    (
        re.compile(r"in partial modification of|in modification of|amended by", re.I),
        "AMENDS",
        0.85,
    ),
    (re.compile(r"consolidat|incorporate the provisions of", re.I), "CONSOLIDATES", 0.85),
    (re.compile(r"clarif", re.I), "CLARIFIES", 0.8),
)

# RBI/SEBI documents commonly cite several prior circulars off one cue phrase
# ("... to incorporate the provisions of the Circulars ... bearing reference
# numbers X, Y & Z ..."), so the window is scanned forward from the cue rather
# than backward from each reference number - otherwise only the reference
# nearest the cue would be attributed to it. 350 chars comfortably covers a
# three-item list in the real SEBI fixture; a much longer list, or unrelated
# text that happens to follow within that span, are the known failure modes.
_CUE_WINDOW_CHARS = 350
_HEADER_LINES_SCANNED = 15


@dataclass
class ExtractedReference:
    reference_number: str
    relationship_type: RelationshipType
    confidence: float


def normalize_reference_number(raw: str) -> str:
    return re.sub(r"\s*([./])\s*", r"\1", raw.strip()).upper()


def parse_relationship_type(raw: str) -> RelationshipType:
    """Validates a value read back out of unresolved_references.relationship_type
    (a plain TEXT column) against the same closed set its CHECK constraint
    enforces, rather than trusting it via a bare cast."""
    if raw not in _RELATIONSHIP_TYPES:
        raise ValueError(f"not a known relationship type: {raw!r}")
    return cast(RelationshipType, raw)


def extract_reference_number(pages: list[ParsedPage]) -> str | None:
    """A document's own reference number sits in its page-1 header, before the
    first numbered clause - text segment_clauses never captures (clauses.py
    only appends to an already-started clause). Bounding the scan to the first
    few lines avoids picking up an unrelated reference-shaped token later on
    page 1."""
    if not pages:
        return None

    header_lines = pages[0].text.splitlines()[:_HEADER_LINES_SCANNED]
    for line in header_lines:
        match = _REFERENCE_NUMBER_RE.search(line)
        if match is not None:
            return normalize_reference_number(match.group(0))
    return None


def extract_referenced_documents(text: str) -> list[ExtractedReference]:
    best: dict[tuple[str, RelationshipType], float] = {}

    for pattern, relationship_type, confidence in _CUE_PATTERNS:
        for cue_match in pattern.finditer(text):
            window = text[cue_match.end() : cue_match.end() + _CUE_WINDOW_CHARS]
            for ref_match in _REFERENCE_NUMBER_RE.finditer(window):
                reference_number = normalize_reference_number(ref_match.group(0))
                key = (reference_number, relationship_type)
                best[key] = max(confidence, best.get(key, 0.0))

    return [
        ExtractedReference(reference_number=ref, relationship_type=rel, confidence=confidence)
        for (ref, rel), confidence in best.items()
    ]


# Only "para"/"paragraph"/"sub-paragraph" are used as cue words, not "clause" -
# the one "clause N" match found in the real SEBI fixture ("Clause 3(b) of
# Schedule II of SEBI (Intermediaries) Regulations, 2008") cites an external
# regulation, not a clause of the document being ingested, and a bare small
# integer like "3" is exactly the kind of number likely to collide with a
# real clause_number in the same document.
_CLAUSE_REFERENCE_CUE_RE = re.compile(
    r"\b(?:sub-)?para(?:graph)?s?\s+(?P<number>(?:[A-Z]\.)?\d+(?:\.\d+)*)\b",
    re.I,
)
# Lower than document-level confidence (0.8-0.9): this is a newer heuristic
# with a smaller number space (clause numbers are short and more collision-
# prone than reference numbers), calibrated against the two real fixtures
# available at the time this was written - revisit once a fuller corpus run
# surfaces the real failure shapes, same caveat as _REFERENCE_NUMBER_RE.
_CLAUSE_REFERENCE_CONFIDENCE = 0.7
_CROSS_DOCUMENT_GUARD_CHARS = 80


@dataclass
class ClauseReference:
    source_clause_id: str
    target_clause_id: str
    confidence: float


def extract_clause_references(clauses: list[ClauseRecord]) -> list[ClauseReference]:
    """Matches cue phrases like "para 5.1" against this document's own
    clause_numbers only - a match against a number that isn't a real
    clause_number of this document, or a match immediately followed by a
    reference-number-shaped token ("para 5.1 of Circular RBI/...", i.e. a
    cross-document reference), is dropped rather than guessed at."""
    by_number = {clause.clause_number: clause.clause_id for clause in clauses}
    found: dict[tuple[str, str], float] = {}

    for clause in clauses:
        for match in _CLAUSE_REFERENCE_CUE_RE.finditer(clause.text):
            target_clause_id = by_number.get(match.group("number"))
            if target_clause_id is None or target_clause_id == clause.clause_id:
                continue
            tail = clause.text[match.end() : match.end() + _CROSS_DOCUMENT_GUARD_CHARS]
            if _REFERENCE_NUMBER_RE.search(tail):
                continue
            key = (clause.clause_id, target_clause_id)
            found[key] = max(_CLAUSE_REFERENCE_CONFIDENCE, found.get(key, 0.0))

    return [
        ClauseReference(source_clause_id=source, target_clause_id=target, confidence=confidence)
        for (source, target), confidence in found.items()
    ]
