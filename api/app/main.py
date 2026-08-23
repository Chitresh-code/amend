from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes.api_keys import router as api_keys_router
from app.api.routes.auth import router as auth_router
from app.api.routes.clauses import router as clauses_router
from app.api.routes.conversations import router as conversations_router
from app.api.routes.credentials import router as credentials_router
from app.api.routes.diff import router as diff_router
from app.api.routes.documents import router as documents_router
from app.api.routes.embedding_indexes import router as embedding_indexes_router
from app.api.routes.health import router as health_router
from app.api.routes.models import router as models_router
from app.api.routes.query import router as query_router
from app.api.routes.search import router as search_router
from app.config import settings
from app.db import close_pool, open_pool
from app.graph.db import close_async_driver, open_async_driver
from app.redis import close_redis, open_redis


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    await open_pool()
    open_redis()
    await open_async_driver()
    yield
    await close_async_driver()
    await close_redis()
    await close_pool()


app = FastAPI(title="Amend API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_allowed_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router)
app.include_router(credentials_router)
app.include_router(conversations_router)
app.include_router(api_keys_router)
app.include_router(embedding_indexes_router)
app.include_router(search_router)
app.include_router(documents_router)
app.include_router(diff_router)
app.include_router(clauses_router)
app.include_router(models_router)
app.include_router(query_router)
app.include_router(health_router)
