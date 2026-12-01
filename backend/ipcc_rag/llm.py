"""Where Claude is called from: the same SDK and request shape, different hosts.

    make_client("anthropic")   Claude API, ANTHROPIC_API_KEY
    make_client("bedrock")     Claude on Amazon Bedrock, AWS credentials (instance role, profile, env);
                               region from AWS_REGION / AWS_DEFAULT_REGION; model ids are Bedrock ids,
                               e.g. an inference profile like "eu.anthropic.claude-haiku-5-5-..."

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


def supports_server_fallbacks(provider: str) -> bool:
    """Server-side model fallbacks are a Claude API feature; Bedrock rejects the beta."""
    return provider == "anthropic"
