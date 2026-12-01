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
    agent_model: str = os.environ.get("IPCC_AGENT_MODEL", "claude-opus-5-5")
    agent_effort: str = os.environ.get("IPCC_AGENT_EFFORT", "medium")
    figures_dir: Path = Path(os.environ.get("IPCC_FIGURES_DIR", Path(__file__).resolve().parents[2] / "output" / "figures"))
    threads: int = int(os.environ.get("IPCC_THREADS", 4))
    cors_origins: list = field(default_factory=lambda: _list("IPCC_CORS_ORIGINS", "http://localhost:5173"))
    # caches (Redis); empty URL disables every layer
    redis_url: str = os.environ.get("IPCC_REDIS_URL", "redis://localhost:6379/0")
    cache_ttl_days: float = float(os.environ.get("IPCC_CACHE_TTL_DAYS", 30))
    semantic_threshold: float = float(os.environ.get("IPCC_SEMANTIC_THRESHOLD", 0.96))  # see evaluation/semantic_threshold.py
    # load the embedding model at startup (off in tests)
    load_models: bool = os.environ.get("IPCC_LOAD_MODELS", "1") == "1"


settings = Settings()
