from app.agents.query_agent import ConversationTurnContext, build_query_understanding_prompt


def test_build_query_understanding_prompt_with_no_prior_turns_returns_bare_query():
    prompt = build_query_understanding_prompt("What are the KYC requirements?", [])
    assert prompt == "What are the KYC requirements?"


def test_build_query_understanding_prompt_includes_conversation_history():
    prior_turns = [
        ConversationTurnContext(
            question="What are the IT outsourcing requirements for banks?",
            answer="Banks must maintain a board-approved outsourcing policy.",
        )
    ]

    prompt = build_query_understanding_prompt("What about NBFCs specifically?", prior_turns)

    assert "Q: What are the IT outsourcing requirements for banks?" in prompt
    assert "A: Banks must maintain a board-approved outsourcing policy." in prompt
    assert prompt.endswith("Current question: What about NBFCs specifically?")


def test_build_query_understanding_prompt_includes_multiple_turns_in_order():
    prior_turns = [
        ConversationTurnContext(question="Q1", answer="A1"),
        ConversationTurnContext(question="Q2", answer="A2"),
    ]

    prompt = build_query_understanding_prompt("Q3", prior_turns)

    assert prompt.index("Q1") < prompt.index("Q2") < prompt.index("Q3")
