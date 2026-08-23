from pydantic import BaseModel


class ModelProviderStatus(BaseModel):
    provider: str
    configured: bool
    model_id: str | None = None
    key_suffix: str | None = None
    base_url: str | None = None
    is_default: bool = False


class EmbeddingIndexOption(BaseModel):
    embedding_model_id: str
    provider: str
    model_id: str
    is_default: bool


class ModelsResponse(BaseModel):
    providers: list[ModelProviderStatus]
    embedding_indexes: list[EmbeddingIndexOption]
