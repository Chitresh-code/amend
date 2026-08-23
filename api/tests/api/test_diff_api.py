from datetime import UTC, datetime

import app.api.routes.diff as diff_module
from app.agents.diff_agent import ChangeClassification
from app.auth.csrf import CSRF_HEADER_NAME
from app.config import settings


def _login(client, seed_user):
    seed_user(email="analyst@example.com", password="correct-horse-battery")
    client.post(
        "/v1/auth/login",
        json={"email": "analyst@example.com", "password": "correct-horse-battery"},
    )
    return {CSRF_HEADER_NAME: client.cookies[settings.csrf_cookie_name]}


def _configure_credential(client, headers) -> None:
    client.post(
        "/v1/credentials",
        json={"provider": "anthropic", "model_id": "claude-sonnet-4-5", "api_key": "sk-ant-test"},
        headers=headers,
    )


def _seed_document(db_conn, *, document_id: str) -> None:
    db_conn.execute(
        """
        INSERT INTO documents
            (document_id, regulator, document_type, title, source_url, source_checksum,
             retrieved_at, parser_version, ingestion_version)
        VALUES (%(document_id)s, 'RBI', 'circular', 'Doc', 'https://rbi.org.in/x.pdf', 'a',
                %(now)s, '1.0.0', '1.0.0')
        """,
        {"document_id": document_id, "now": datetime.now(UTC)},
    )


def _seed_diff_corpus(db_conn) -> None:
    _seed_document(db_conn, document_id="rbi:diff-api-source")
    _seed_document(db_conn, document_id="rbi:diff-api-target")
    db_conn.execute(
        "INSERT INTO clauses (clause_id, document_id, clause_number, text) VALUES "
        "('rbi:diff-api-source:0', 'rbi:diff-api-source', '1', 'Unchanged text.'), "
        "('rbi:diff-api-source:1', 'rbi:diff-api-source', '2', 'Report within 15 days.'), "
        "('rbi:diff-api-source:2', 'rbi:diff-api-source', '3', 'This clause is dropped.'), "
        "('rbi:diff-api-source:3', 'rbi:diff-api-source', '4.2', 'Retain records for 5 years.')"
    )
    db_conn.execute(
        "INSERT INTO clauses (clause_id, document_id, clause_number, text) VALUES "
        "('rbi:diff-api-target:0', 'rbi:diff-api-target', '1', 'Unchanged text.'), "
        "('rbi:diff-api-target:1', 'rbi:diff-api-target', '2', 'Report within 7 days.'), "
        "('rbi:diff-api-target:2', 'rbi:diff-api-target', '4.3', 'Retain records for 5 years.'), "
        "('rbi:diff-api-target:3', 'rbi:diff-api-target', '5', 'This clause is new.')"
    )


def _use_fake_agent(monkeypatch) -> None:
    # Same substitution boundary as test_query_api.py's _use_fake_agents:
    # build_model needs a provider SDK extra this environment doesn't
    # install, and classify_changes is a real Strands Agent call
    # (CODING_STANDARDS.md - not mocked to prove it "worked"). Everything
    # else - document lookup, clause alignment, credential resolution,
    # deterministic classification fallback - runs for real.
    monkeypatch.setattr(diff_module, "build_model", lambda **kwargs: object())

    async def _fake_classify(model, pairs):
        return [
            ChangeClassification(
                clause_number="2",
                change_type="deadline_changed",
                description="The reporting deadline was shortened from 15 to 7 days.",
            )
        ]

    monkeypatch.setattr(diff_module, "classify_changes", _fake_classify)


def test_diff_requires_auth(client):
    resp = client.get(
        "/v1/documents/rbi:diff-api-source/diff/rbi:diff-api-target",
        params={"model_provider": "anthropic", "model_id": "claude-sonnet-4-5"},
    )
    assert resp.status_code == 401


def test_diff_without_model_returns_model_required_error(client, seed_user):
    headers = _login(client, seed_user)

    resp = client.get("/v1/documents/rbi:diff-api-source/diff/rbi:diff-api-target", headers=headers)

    assert resp.status_code == 400
    assert resp.json()["detail"]["error"] == "model_required"


def test_diff_with_unsupported_provider_returns_400(client, seed_user):
    headers = _login(client, seed_user)

    resp = client.get(
        "/v1/documents/rbi:diff-api-source/diff/rbi:diff-api-target",
        params={"model_provider": "cohere", "model_id": "command-r"},
        headers=headers,
    )

    assert resp.status_code == 400


def test_diff_with_unknown_source_document_returns_404(client, seed_user, db_conn):
    headers = _login(client, seed_user)
    _seed_document(db_conn, document_id="rbi:diff-api-target")

    resp = client.get(
        "/v1/documents/does-not-exist/diff/rbi:diff-api-target",
        params={"model_provider": "anthropic", "model_id": "claude-sonnet-4-5"},
        headers=headers,
    )

    assert resp.status_code == 404


def test_diff_without_configured_credential_returns_424(client, seed_user, db_conn):
    headers = _login(client, seed_user)
    _seed_diff_corpus(db_conn)

    resp = client.get(
        "/v1/documents/rbi:diff-api-source/diff/rbi:diff-api-target",
        params={"model_provider": "anthropic", "model_id": "claude-sonnet-4-5"},
        headers=headers,
    )

    assert resp.status_code == 424


def test_diff_returns_structural_and_semantic_changes(client, seed_user, db_conn, monkeypatch):
    headers = _login(client, seed_user)
    _configure_credential(client, headers)
    _seed_diff_corpus(db_conn)
    _use_fake_agent(monkeypatch)

    resp = client.get(
        "/v1/documents/rbi:diff-api-source/diff/rbi:diff-api-target",
        params={"model_provider": "anthropic", "model_id": "claude-sonnet-4-5"},
        headers=headers,
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["source_document_id"] == "rbi:diff-api-source"
    assert body["target_document_id"] == "rbi:diff-api-target"

    assert [c["clause_number"] for c in body["added"]] == ["5"]
    assert [c["clause_number"] for c in body["removed"]] == ["3"]
    assert [c["clause_number"] for c in body["modified"]] == ["2"]
    assert len(body["renumbered"]) == 1
    assert body["renumbered"][0]["source"]["clause_number"] == "4.2"
    assert body["renumbered"][0]["target"]["clause_number"] == "4.3"

    assert len(body["semantic_changes"]) == 1
    assert body["semantic_changes"][0]["clause_number"] == "2"
    assert body["semantic_changes"][0]["change_type"] == "deadline_changed"
