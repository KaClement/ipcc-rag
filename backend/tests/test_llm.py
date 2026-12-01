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


def test_effort_only_for_models_that_take_it():
    assert llm.output_config("claude-haiku-5-5", "low") == {"effort": "low"}
    haiku45 = "eu.anthropic.claude-haiku-4-5-20251001-v1:0"
    assert llm.output_config(haiku45, "low") == {}
    assert llm.output_config(haiku45, "low", format={"type": "json_schema"}) == {"format": {"type": "json_schema"}}

