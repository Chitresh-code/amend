import pytest

from app.agents.models import UnsupportedProviderError, build_model


def test_build_model_raises_for_unsupported_provider():
    with pytest.raises(UnsupportedProviderError):
        build_model("cohere", "some-model", "fake-key")
