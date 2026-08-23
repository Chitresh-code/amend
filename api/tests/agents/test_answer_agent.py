from datetime import date

from app.agents.answer_agent import AnswerEvidence, build_answer_generation_prompt
from app.agents.query_agent import QueryIntent


def _evidence(**overrides: object) -> AnswerEvidence:
    defaults: dict[str, object] = {
        "clause_id": "clause_x",
        "clause_number": "4.2",
        "clause_text": "Regulated entities must report within 15 days.",
        "document_id": "document_x",
        "document_title": "Circular on Reporting",
        "regulator": "RBI",
        "reference_number": "RBI/2023-24/1",
        "publication_date": date(2023, 4, 1),
        "status": "active",
        "page_number": 7,
        "source_url": "https://rbi.org.in/x.pdf",
    }
    defaults.update(overrides)
    return AnswerEvidence(**defaults)  # type: ignore[arg-type]


def test_build_answer_generation_prompt_includes_question_and_intent():
    intent = QueryIntent(intent="CURRENT_REQUIREMENT")
    prompt = build_answer_generation_prompt(
        "What is the reporting deadline?", intent, [_evidence()]
    )

    assert "Question: What is the reporting deadline?" in prompt
    assert "Detected intent: CURRENT_REQUIREMENT" in prompt


def test_build_answer_generation_prompt_labels_evidence_with_clause_metadata():
    intent = QueryIntent(intent="CURRENT_REQUIREMENT")
    prompt = build_answer_generation_prompt("q", intent, [_evidence()])

    assert "clause_id=clause_x" in prompt
    assert "clause_number=4.2" in prompt
    assert "status=active" in prompt
    assert "Regulated entities must report within 15 days." in prompt


def test_build_answer_generation_prompt_numbers_multiple_evidence_items():
    intent = QueryIntent(intent="CURRENT_REQUIREMENT")
    evidence = [_evidence(clause_id="clause_x"), _evidence(clause_id="clause_y")]

    prompt = build_answer_generation_prompt("q", intent, evidence)

    assert "[1] clause_id=clause_x" in prompt
    assert "[2] clause_id=clause_y" in prompt
