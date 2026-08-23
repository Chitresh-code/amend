from typing import Any

from strands.models.model import Model


class UnsupportedProviderError(Exception):
    pass


# strands-agents' AnthropicModel requires max_tokens as a top-level config
# key (verified against the installed SDK, api/.venv/.../strands/models/
# anthropic.py's AnthropicConfig - PRD §70.3's illustrative sample omits it).
# Not a caller-facing request field; a caller can still override it via
# params={"max_tokens": ...}.
DEFAULT_ANTHROPIC_MAX_TOKENS = 4096


def build_model(
    provider: str,
    model_id: str,
    api_key: str,
    base_url: str | None = None,
    params: dict[str, Any] | None = None,
) -> Model:
    """PRD §70.3. `api_key` is the caller's own decrypted BYOK credential,
    resolved just before this call (app/agents/credentials.py) and never
    retained beyond it. Ollama has no api_key concept in Strands'
    OllamaModel (self-hosted, unauthenticated by design); its credential's
    `api_key` is stored (POST /v1/credentials requires one for every
    provider, ADR 0004) but unused here, and `base_url` supplies the host
    instead.
    """
    if provider == "anthropic":
        from strands.models.anthropic import AnthropicModel

        client_args: dict[str, Any] = {"api_key": api_key}
        if base_url:
            client_args["base_url"] = base_url
        merged_params = dict(params) if params else {}
        max_tokens = merged_params.pop("max_tokens", DEFAULT_ANTHROPIC_MAX_TOKENS)
        return AnthropicModel(
            client_args=client_args, model_id=model_id, max_tokens=max_tokens, params=merged_params
        )

    if provider == "openai":
        from strands.models.openai import OpenAIModel

        client_args = {"api_key": api_key}
        if base_url:
            client_args["base_url"] = base_url
        return OpenAIModel(client_args=client_args, model_id=model_id, params=params or {})

    if provider == "gemini":
        from strands.models.gemini import GeminiModel

        client_args = {"api_key": api_key}
        if base_url:
            client_args["http_options"] = {"base_url": base_url}
        return GeminiModel(client_args=client_args, model_id=model_id, params=params or {})

    if provider == "ollama":
        from strands.models.ollama import OllamaModel

        host = base_url or "http://localhost:11434"
        return OllamaModel(host, model_id=model_id, **(params or {}))

    raise UnsupportedProviderError(provider)
