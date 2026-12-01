"""Settings from environment variables (12-factor): the same image runs locally and on AWS."""
import os
from dataclasses import dataclass, field
from pathlib import Path


def _list(name, default):
    return [x.strip() for x in (os.environ.get(name) or default).split(",") if x.strip()]


@dataclass(frozen=True)
class Settings:
    database_url: str = os.environ.get("IPCC_DATABASE_URL", "postgresql://ipcc:ipcc@localhost:5433/ipcc")
    embed_model: str = os.environ.get("IPCC_EMBED_MODEL", "e5-large")
    # where Claude runs: "anthropic" (ANTHROPIC_API_KEY) or "bedrock" (AWS credentials + AWS_REGION, Bedrock model id)
    llm_provider: str = os.environ.get("IPCC_LLM_PROVIDER", "anthropic")
    agent_model: str = os.environ.get("IPCC_AGENT_MODEL", "claude-haiku-5-5")
    agent_effort: str = os.environ.get("IPCC_AGENT_EFFORT", "medium")
    # role used by the agent's run_sql tool (SELECT on a few tables only; created at startup)
    agent_database_url: str = os.environ.get("IPCC_AGENT_DATABASE_URL",
                                             "postgresql://ipcc_agent:ipcc_agent@localhost:5433/ipcc")
    topic_check: bool = os.environ.get("IPCC_TOPIC_CHECK", "1") == "1"      # screen off-topic questions first
    # X-Admin-Token value that allows no_cache on /api/ask; empty = nobody can bypass the cache
    admin_token: str = os.environ.get("IPCC_ADMIN_TOKEN", "")
    figures_dir: Path = Path(os.environ.get("IPCC_FIGURES_DIR", Path(__file__).resolve().parents[2] / "output" / "figures"))
    threads: int = int(os.environ.get("IPCC_THREADS", 4))
    cors_origins: list = field(default_factory=lambda: _list("IPCC_CORS_ORIGINS", "http://localhost:5173"))
    # caches (Redis); empty URL disables every layer
    redis_url: str = os.environ.get("IPCC_REDIS_URL", "redis://:ipcc-dev-redis@localhost:6379/0")
    cache_ttl_days: float = float(os.environ.get("IPCC_CACHE_TTL_DAYS", 7))
    semantic_threshold: float = float(os.environ.get("IPCC_SEMANTIC_THRESHOLD", 0.96))  # see evaluation/semantic_threshold.py
    # load the embedding model at startup (off in tests)
    load_models: bool = os.environ.get("IPCC_LOAD_MODELS", "1") == "1"


settings = Settings()
