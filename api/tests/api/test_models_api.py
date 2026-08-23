from app.auth.csrf import CSRF_HEADER_NAME
from app.config import settings


def _login(client, seed_user):
    seed_user(email="analyst@example.com", password="correct-horse-battery")
    client.post(
        "/v1/auth/login",
        json={"email": "analyst@example.com", "password": "correct-horse-battery"},
    )
    return {CSRF_HEADER_NAME: client.cookies[settings.csrf_cookie_name]}


def test_get_models_requires_auth(client):
    resp = client.get("/v1/models")
    assert resp.status_code == 401


def test_get_models_lists_every_enabled_provider_as_unconfigured_by_default(client, seed_user):
    headers = _login(client, seed_user)

    resp = client.get("/v1/models", headers=headers)

    assert resp.status_code == 200
    body = resp.json()
    assert {p["provider"] for p in body["providers"]} == set(settings.enabled_model_providers_list)
    assert all(p["configured"] is False for p in body["providers"])
    assert all(p["model_id"] is None for p in body["providers"])
    assert body["embedding_indexes"] == []


def test_get_models_reflects_a_configured_credential(client, seed_user):
    headers = _login(client, seed_user)
    client.post(
        "/v1/credentials",
        json={"provider": "anthropic", "model_id": "claude-sonnet-4-5", "api_key": "sk-ant-wxyz"},
        headers=headers,
    )

    resp = client.get("/v1/models", headers=headers)

    assert resp.status_code == 200
    providers_by_id = {p["provider"]: p for p in resp.json()["providers"]}
    assert providers_by_id["anthropic"] == {
        "provider": "anthropic",
        "configured": True,
        "model_id": "claude-sonnet-4-5",
        "key_suffix": "wxyz",
        "base_url": None,
        "is_default": True,
    }
    assert providers_by_id["openai"]["configured"] is False


def test_get_models_only_lists_ready_embedding_indexes(client, seed_user, db_conn):
    headers = _login(client, seed_user)
    db_conn.execute(
        "INSERT INTO embedding_models (embedding_model_id, provider, model_id, dimension, status) "
        "VALUES ('voyage:voyage-law-2', 'voyage', 'voyage-law-2', 1024, 'registered'), "
        "('openai:text-embedding-3-large', 'openai', 'text-embedding-3-large', 3072, 'ready')"
    )

    resp = client.get("/v1/models", headers=headers)

    assert resp.status_code == 200
    body = resp.json()
    assert body["embedding_indexes"] == [
        {
            "embedding_model_id": "openai:text-embedding-3-large",
            "provider": "openai",
            "model_id": "text-embedding-3-large",
            "is_default": False,
        }
    ]
