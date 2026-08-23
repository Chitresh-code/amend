from app.agents.diff_agent import ChangeClassification
from app.pipeline.diff import ClauseSnapshot, align_clauses, resolve_semantic_changes


def _clause(clause_id: str, clause_number: str, text: str) -> ClauseSnapshot:
    return ClauseSnapshot(
        clause_id=clause_id, clause_number=clause_number, heading=None, text=text, page_number=1
    )


def test_align_clauses_omits_unchanged_clause():
    source = [_clause("s1", "1", "Report within 15 days.")]
    target = [_clause("t1", "1", "Report within 15 days.")]

    result = align_clauses(source, target)

    assert result.added == []
    assert result.removed == []
    assert result.modified == []
    assert result.renumbered == []


def test_align_clauses_treats_whitespace_only_difference_as_unchanged():
    source = [_clause("s1", "1", "Report  within 15 days.")]
    target = [_clause("t1", "1", "Report within 15 days.")]

    result = align_clauses(source, target)

    assert result.modified == []


def test_align_clauses_detects_modified_clause():
    source = [_clause("s1", "1", "Report within 15 days.")]
    target = [_clause("t1", "1", "Report within 7 days.")]

    result = align_clauses(source, target)

    assert len(result.modified) == 1
    assert result.modified[0].clause_number == "1"
    assert result.modified[0].source.clause_id == "s1"
    assert result.modified[0].target.clause_id == "t1"


def test_align_clauses_detects_removed_and_added():
    source = [_clause("s1", "1", "A"), _clause("s2", "2", "B")]
    target = [_clause("t1", "1", "A"), _clause("t2", "3", "C")]

    result = align_clauses(source, target)

    assert [c.clause.clause_id for c in result.removed] == ["s2"]
    assert [c.clause.clause_id for c in result.added] == ["t2"]


def test_align_clauses_detects_renumbered_on_exact_text_match():
    source = [_clause("s1", "4.2", "Entities must retain records for 5 years.")]
    target = [_clause("t1", "4.3", "Entities must retain records for 5 years.")]

    result = align_clauses(source, target)

    assert result.removed == []
    assert result.added == []
    assert len(result.renumbered) == 1
    assert result.renumbered[0].source.clause_number == "4.2"
    assert result.renumbered[0].target.clause_number == "4.3"


def test_align_clauses_does_not_renumber_on_near_miss_text():
    source = [_clause("s1", "4.2", "Entities must retain records for 5 years.")]
    target = [_clause("t1", "4.3", "Entities must retain records for 7 years.")]

    result = align_clauses(source, target)

    assert result.renumbered == []
    assert [c.clause.clause_id for c in result.removed] == ["s1"]
    assert [c.clause.clause_id for c in result.added] == ["t1"]


def test_resolve_semantic_changes_uses_matched_classification():
    source = _clause("s1", "1", "Report within 15 days.")
    target = _clause("t1", "1", "Report within 7 days.")
    modified = align_clauses([source], [target]).modified
    classifications = [
        ChangeClassification(
            clause_number="1", change_type="deadline_changed", description="Deadline shortened."
        )
    ]

    result = resolve_semantic_changes(modified, classifications)

    assert len(result) == 1
    assert result[0].change_type == "deadline_changed"
    assert result[0].description == "Deadline shortened."
    assert result[0].source_clause_id == "s1"
    assert result[0].target_clause_id == "t1"


def test_resolve_semantic_changes_falls_back_when_clause_not_classified():
    source = _clause("s1", "1", "Report within 15 days.")
    target = _clause("t1", "1", "Report within 7 days.")
    modified = align_clauses([source], [target]).modified

    result = resolve_semantic_changes(modified, classifications=[])

    assert len(result) == 1
    assert result[0].change_type == "potential_semantic_change"
    assert result[0].description == "Automatic classification unavailable for this change."
