from neo4j import AsyncDriver, AsyncGraphDatabase, Driver, GraphDatabase

from app.config import settings


def get_driver() -> Driver:
    return GraphDatabase.driver(
        settings.neo4j_uri, auth=(settings.neo4j_user, settings.neo4j_password)
    )


_async_driver: AsyncDriver | None = None


async def open_async_driver() -> None:
    # Same reasoning as app/db.py's pool: the driver holds connections bound
    # to the event loop it was created on, so it is (re)created per app
    # lifespan rather than once at import time.
    global _async_driver
    _async_driver = AsyncGraphDatabase.driver(
        settings.neo4j_uri, auth=(settings.neo4j_user, settings.neo4j_password)
    )
    await _async_driver.verify_connectivity()


async def close_async_driver() -> None:
    global _async_driver
    if _async_driver is not None:
        await _async_driver.close()
        _async_driver = None


def get_async_driver() -> AsyncDriver:
    assert _async_driver is not None, "async neo4j driver not open; call open_async_driver() first"
    return _async_driver
