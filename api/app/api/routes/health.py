from typing import Literal

from fastapi import APIRouter, Response

from app.db import get_pool
from app.graph.db import get_async_driver
from app.redis import get_redis_client
from app.schemas.health import ComponentStatus, HealthResponse

router = APIRouter(tags=["health"])


async def _check_postgres() -> ComponentStatus:
    try:
        async with get_pool().connection() as conn:
            await conn.execute("SELECT 1")
        return ComponentStatus(status="ok")
    except Exception as exc:
        return ComponentStatus(status="error", detail=str(exc))


async def _check_neo4j() -> ComponentStatus:
    try:
        await get_async_driver().verify_connectivity()
        return ComponentStatus(status="ok")
    except Exception as exc:
        return ComponentStatus(status="error", detail=str(exc))


async def _check_redis() -> ComponentStatus:
    try:
        await get_redis_client().ping()
        return ComponentStatus(status="ok")
    except Exception as exc:
        return ComponentStatus(status="error", detail=str(exc))


@router.get("/health", response_model=HealthResponse)
async def health(response: Response) -> HealthResponse:
    """PRD §41. Checks the storage/cache Amend itself is directly responsible
    for keeping reachable (PostgreSQL, Neo4j, Redis - the session store,
    app/redis.py). "embedding service"/"model service" are excluded: under
    BYOK (PRD §70) they are per-request caller credentials, not standalone
    services this deployment runs or could meaningfully probe here - a
    provider outage surfaces as a query-time error (§70.2's 424), not a
    health-check dimension. No auth: infra probes (load balancer / container
    orchestrator liveness checks) can't present a session or API key.
    """
    checks = {
        "api": ComponentStatus(status="ok"),
        "postgres": await _check_postgres(),
        "neo4j": await _check_neo4j(),
        "redis": await _check_redis(),
    }
    overall: Literal["ok", "degraded"] = (
        "ok" if all(c.status == "ok" for c in checks.values()) else "degraded"
    )
    if overall != "ok":
        response.status_code = 503
    return HealthResponse(status=overall, checks=checks)
