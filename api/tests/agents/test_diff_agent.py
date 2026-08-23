from app.agents.diff_agent import ModifiedClausePair, build_diff_classification_prompt


def _pair(**overrides: object) -> ModifiedClausePair:
    defaults: dict[str, object] = {
        "clause_number": "4.2",
        "source_text": "Report within 15 days.",
        "target_text": "Report within 7 days.",
    }
    defaults.update(overrides)
    return ModifiedClausePair(**defaults)  # type: ignore[arg-type]


def test_build_diff_classification_prompt_labels_before_and_after():
    prompt = build_diff_classification_prompt([_pair()])

    assert "clause_number=4.2" in prompt
    assert "before: Report within 15 days." in prompt
    assert "after: Report within 7 days." in prompt


def test_build_diff_classification_prompt_numbers_multiple_pairs():
    pairs = [_pair(clause_number="1"), _pair(clause_number="2")]

    prompt = build_diff_classification_prompt(pairs)

    assert "[1] clause_number=1" in prompt
    assert "[2] clause_number=2" in prompt
