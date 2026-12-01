"""Where Claude is called from: the same SDK and request shape, different hosts.

    make_client("anthropic")   Claude API, ANTHROPIC_API_KEY
    make_client("bedrock")     Claude on Amazon Bedrock, AWS credentials (instance role, profile, env);
                               region from AWS_REGION / AWS_DEFAULT_REGION; model ids are Bedrock ids,
                               e.g. the EU inference profile "eu.anthropic.claude-haiku-4-5-20251001-v1:0"

Both clients expose client.beta.messages.create(...) and return the same message types, so the agent loop,
the guards and the caches do not change with the provider.
"""
import anthropic
from anthropic.lib.bedrock import AnthropicBedrock

PROVIDERS = ("anthropic", "bedrock")


def make_client(provider: str = "anthropic"):
    if provider == "anthropic":
        return anthropic.Anthropic()
    if provider == "bedrock":
        return AnthropicBedrock()            # needs the "bedrock" extra (boto3) for request signing
    raise ValueError(f"unknown LLM provider {provider!r}; expected one of {PROVIDERS}")


# models that reject output_config.effort (400 "This model does not support the effort parameter")
_NO_EFFORT = ("haiku-4-5", "claude-3")


def supports_effort(model: str) -> bool:
    return not any(m in model for m in _NO_EFFORT)


def output_config(model: str, effort: str, **extra) -> dict:
    """output_config with the effort level when the model takes one (plus e.g. a JSON output format)."""
    return {**({"effort": effort} if supports_effort(model) else {}), **extra}


def supports_server_fallbacks(provider: str) -> bool:
    """Server-side model fallbacks are a Claude API feature; Bedrock rejects the beta."""
    return provider == "anthropic"
