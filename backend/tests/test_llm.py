import anthropic
import pytest
from anthropic.lib.bedrock import AnthropicBedrock

from ipcc_rag import llm


def test_make_client_per_provider(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    monkeypatch.setenv("AWS_REGION", "eu-central-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "x")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "x")
    assert type(llm.make_client("anthropic")) is anthropic.Anthropic
    assert isinstance(llm.make_client("bedrock"), AnthropicBedrock)
    with pytest.raises(ValueError):
        llm.make_client("other")


def test_server_fallbacks_only_on_claude_api():
    assert llm.supports_server_fallbacks("anthropic")
    assert not llm.supports_server_fallbacks("bedrock")
