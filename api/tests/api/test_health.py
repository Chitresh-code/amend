from app.api.routes import health as health_module


def test_health_returns_ok_when_all_dependencies_healthy(client):
    resp = client.get("/health")

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["checks"] == {
        "api": {"status": "ok", "detail": None},
        "postgres": {"status": "ok", "detail": None},
        "neo4j": {"status": "ok", "detail": None},
        "redis": {"status": "ok", "detail": None},
    }


def test_health_requires_no_auth(client):
    resp = client.get("/health")

    assert resp.status_code != 401


def test_health_returns_503_when_postgres_unreachable(client, monkeypatch):
    def _broken_pool():
        raise RuntimeError("connection pool not open; call open_pool() first")

    monkeypatch.setattr(health_module, "get_pool", _broken_pool)

    resp = client.get("/health")

    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "degraded"
    assert body["checks"]["postgres"]["status"] == "error"
    assert body["checks"]["neo4j"]["status"] == "ok"
    assert body["checks"]["redis"]["status"] == "ok"


def test_health_returns_503_when_neo4j_unreachable(client, monkeypatch):
    def _broken_driver():
        raise RuntimeError("async neo4j driver not open; call open_async_driver() first")

    monkeypatch.setattr(health_module, "get_async_driver", _broken_driver)

    resp = client.get("/health")

    assert resp.status_code == 503
    body = resp.json()
    assert body["checks"]["neo4j"]["status"] == "error"
    assert body["checks"]["postgres"]["status"] == "ok"


def test_health_returns_503_when_redis_unreachable(client, monkeypatch):
    def _broken_redis():
        raise RuntimeError("redis client not open; call open_redis() first")

    monkeypatch.setattr(health_module, "get_redis_client", _broken_redis)

    resp = client.get("/health")

    assert resp.status_code == 503
    body = resp.json()
    assert body["checks"]["redis"]["status"] == "error"
    assert body["checks"]["postgres"]["status"] == "ok"
