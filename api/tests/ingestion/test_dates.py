from datetime import date

from app.ingestion.clauses import ClauseRecord
from app.ingestion.dates import extract_effective_from, parse_date


def test_parse_date_accepts_full_month_name():
    assert parse_date("May 22, 2020") == date(2020, 5, 22)


def test_parse_date_accepts_abbreviated_month_name():
    assert parse_date("Jan 3, 2026") == date(2026, 1, 3)


def test_parse_date_returns_none_for_unparseable_text():
    assert parse_date("sometime next year") is None


def test_parse_date_returns_none_for_empty_or_missing_text():
    assert parse_date("") is None
    assert parse_date(None) is None


def test_extract_effective_from_matches_with_effect_from_cue():
    clauses = [
        ClauseRecord(
            clause_id="rbi:test#0",
            clause_number="1",
            heading="Timelines",
            text="with effect from May 22, 2020, the time period for completion is extended.",
            page_number=1,
        )
    ]

    assert extract_effective_from(clauses) == {"rbi:test#0": date(2020, 5, 22)}


def test_extract_effective_from_matches_w_e_f_cue():
    clauses = [
        ClauseRecord(
            clause_id="sebi:test#0",
            clause_number="10D",
            heading="Effective date",
            text="This applies to filings made on or after the effective date, i.e., "
            "w.e.f. January 03, 2026.",
            page_number=1,
        )
    ]

    assert extract_effective_from(clauses) == {"sebi:test#0": date(2026, 1, 3)}


def test_extract_effective_from_tolerates_a_line_break_inside_the_date():
    clauses = [
        ClauseRecord(
            clause_id="rbi:test#1",
            clause_number="2",
            heading="Documentary evidence",
            text="has been discontinued with effect from December\n1, 2016 as the same is "
            "available in IDPMS.",
            page_number=1,
        )
    ]

    assert extract_effective_from(clauses) == {"rbi:test#1": date(2016, 12, 1)}


def test_extract_effective_from_absent_for_clauses_without_the_cue():
    clauses = [
        ClauseRecord(
            clause_id="rbi:test#2",
            clause_number="3",
            heading="Scope",
            text="This Master Direction applies to all Authorised Dealers.",
            page_number=1,
        )
    ]

    assert extract_effective_from(clauses) == {}


def test_extract_effective_from_only_maps_clauses_containing_the_cue():
    clauses = [
        ClauseRecord(
            clause_id="rbi:test#3",
            clause_number="1",
            heading="Scope",
            text="No date here.",
            page_number=1,
        ),
        ClauseRecord(
            clause_id="rbi:test#4",
            clause_number="2",
            heading="Timelines",
            text="With effect from July 01, 1998, a merchant banker shall undertake only "
            "permitted activities.",
            page_number=1,
        ),
    ]

    assert extract_effective_from(clauses) == {"rbi:test#4": date(1998, 7, 1)}
