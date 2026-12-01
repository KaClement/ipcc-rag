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


# Rate limits (429) and overload (529) are retried with exponential backoff that honours retry-after; a low
# requests-per-minute quota (Bedrock: 10/min for a new account) then means a slower answer, not an error.
MAX_RETRIES = 6


def make_client(provider: str = "anthropic"):
    if provider == "anthropic":
        return anthropic.Anthropic(max_retries=MAX_RETRIES)
    if provider == "bedrock":
        return AnthropicBedrock(max_retries=MAX_RETRIES)   # needs the "bedrock" extra (boto3) for request signing
    raise ValueError(f"unknown LLM provider {provider!r}; expected one of {PROVIDERS}")


# Older models reject output_config.effort (400 "This model does not support the effort parameter").
# No temperature either: the API rejects it ("temperature: Extra inputs are not permitted"), so repeat answers
# come from the cache, not from sampling settings.
_OLDER = ("haiku-4-5", "claude-3")


def supports_effort(model: str) -> bool:
    return not any(m in model for m in _OLDER)


def output_config(model: str, effort: str, **extra) -> dict:
    """output_config with the effort level when the model takes one (plus e.g. a JSON output format)."""
    return {**({"effort": effort} if supports_effort(model) else {}), **extra}


def supports_server_fallbacks(provider: str) -> bool:
    """Server-side model fallbacks are a Claude API feature; Bedrock rejects the beta."""
    return provider == "anthropic"
