"""Centralized configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(REPO_ROOT / ".env", override=False)


def _bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    repo_root: Path = REPO_ROOT
    data_dir: Path = field(default_factory=lambda: REPO_ROOT / "data")
    downloads_dir: Path = field(default_factory=lambda: REPO_ROOT / "data" / "downloads")
    raw_store_dir: Path = field(
        default_factory=lambda: Path(os.getenv("RAW_STORAGE_DIR", str(REPO_ROOT / "data" / "raw_store")))
    )
    cache_dir: Path = field(default_factory=lambda: REPO_ROOT / "data" / "cache")

    database_url: str = field(
        default_factory=lambda: os.getenv(
            "DATABASE_URL", f"sqlite:///{(REPO_ROOT / 'data' / 'policy_benchmark.db').as_posix()}"
        )
    )
    raw_storage_backend: str = field(default_factory=lambda: os.getenv("RAW_STORAGE_BACKEND", "local"))

    # Gemini Flash API
    gemini_api_key: str | None = field(
        default_factory=lambda: os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    )
    gemini_extraction_model: str = field(
        default_factory=lambda: os.getenv("GEMINI_EXTRACTION_MODEL", "gemini-2.5-flash")
    )
    gemini_verify_model: str = field(
        default_factory=lambda: os.getenv("GEMINI_VERIFY_MODEL", "gemini-3.5-flash-lite")
    )
    llm_monthly_token_budget: int = field(
        default_factory=lambda: int(os.getenv("LLM_MONTHLY_TOKEN_BUDGET", "2000000"))
    )
    llm_cache_enabled: bool = field(default_factory=lambda: _bool_env("LLM_CACHE_ENABLED", True))
    llm_offline_fallback: bool = field(default_factory=lambda: _bool_env("LLM_OFFLINE_FALLBACK", False))

    # Crawler politeness
    crawler_user_agent: str = field(
        default_factory=lambda: os.getenv(
            "CRAWLER_USER_AGENT",
            "PolicyBenchmarkBot/1.0 (+https://example.org/policy-benchmark; contact=research@example.org)",
        )
    )
    crawler_default_delay_sec: float = field(
        default_factory=lambda: float(os.getenv("CRAWLER_DEFAULT_DELAY_SEC", "1.0"))
    )
    crawler_timeout_sec: int = field(default_factory=lambda: int(os.getenv("CRAWLER_TIMEOUT_SEC", "30")))

    # Validation / trust thresholds
    min_extraction_confidence: float = field(
        default_factory=lambda: float(os.getenv("MIN_EXTRACTION_CONFIDENCE", "0.75"))
    )
    gold_set_f1_drop_limit: float = field(
        default_factory=lambda: float(os.getenv("GOLD_SET_F1_REGRESSION_DROP_LIMIT", "0.05"))
    )

    # Dashboard API
    api_host: str = field(default_factory=lambda: os.getenv("API_HOST", "0.0.0.0"))
    api_port: int = field(default_factory=lambda: int(os.getenv("API_PORT", "8000")))
    api_base_url: str = field(default_factory=lambda: os.getenv("API_BASE_URL", "http://localhost:8000"))

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.downloads_dir.mkdir(parents=True, exist_ok=True)
        self.raw_store_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)


def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_dirs()
    return settings
