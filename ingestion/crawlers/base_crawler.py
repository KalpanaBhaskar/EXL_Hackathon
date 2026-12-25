"""Base crawler enforcing robots.txt, per-domain rate limiting, User-Agent, and content hashing."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import httpx
import yaml
from sqlalchemy.orm import Session

from common.config import get_settings
from common.logging_utils import get_logger
from ingestion.storage import LocalObjectStore, StoreResult, persist_raw_document

logger = get_logger(__name__)

DEFAULT_ALLOWLIST_PATH = Path(__file__).resolve().parent.parent / "config" / "allowed_sources.yaml"


def load_allowlist(path: Path = DEFAULT_ALLOWLIST_PATH) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


class DomainRateLimiter:
    """Simple per-domain polite delay limiter."""

    def __init__(self, default_delay_sec: float = 1.0) -> None:
        self.default_delay_sec = default_delay_sec
        self._last_hit: dict[str, float] = {}

    def wait(self, domain: str, delay_sec: float | None = None) -> None:
        gap = self.default_delay_sec if delay_sec is None else delay_sec
        last = self._last_hit.get(domain, 0.0)
        elapsed = time.monotonic() - last
        if elapsed < gap:
            time.sleep(gap - elapsed)
        self._last_hit[domain] = time.monotonic()


class BaseCrawler(ABC):
    """Abstract crawler inherited by CMS and all commercial payer crawlers."""

    payer_code: str = ""

    def __init__(
        self,
        allowlist_path: Path | None = None,
        object_store: LocalObjectStore | None = None,
    ) -> None:
        self.settings = get_settings()
        self.allowlist = load_allowlist(allowlist_path or DEFAULT_ALLOWLIST_PATH)
        if self.payer_code not in self.allowlist.get("sources", {}):
            raise ValueError(f"Payer '{self.payer_code}' is not registered in allowed_sources.yaml")
        self.source_cfg: dict[str, Any] = self.allowlist["sources"][self.payer_code]
        self.user_agent: str = self.allowlist.get("defaults", {}).get("user_agent", self.settings.crawler_user_agent)
        self.delay_sec: float = float(
            self.source_cfg.get("delay_seconds", self.settings.crawler_default_delay_sec)
        )
        self.rate_limiter = DomainRateLimiter(self.delay_sec)
        self.object_store = object_store or LocalObjectStore(self.settings.raw_store_dir)
        self._robots_cache: dict[str, RobotFileParser | None] = {}

    def is_url_allowed(self, url: str, robots_txt_content: str | None = None) -> bool:
        """Check explicit allow-list prefix and robots.txt rules."""
        parsed = urlparse(url)
        allowed_prefixes = self.source_cfg.get("allowed_paths", [])
        if allowed_prefixes and not any(parsed.path.startswith(p) for p in allowed_prefixes):
            logger.warning(
                "Blocked URL outside allowed_paths",
                extra={"stage": "ingestion", "extra_data": {"payer": self.payer_code, "url": url}},
            )
            return False

        if not self.allowlist.get("defaults", {}).get("respect_robots_txt", True):
            return True

        domain = parsed.netloc
        parser = self._robots_cache.get(domain)
        if parser is None or robots_txt_content is not None:
            parser = RobotFileParser()
            if robots_txt_content is not None:
                parser.parse(robots_txt_content.splitlines())
            else:
                robots_url = self.source_cfg.get("robots_url") or f"{parsed.scheme}://{domain}/robots.txt"
                try:
                    resp = httpx.get(
                        robots_url,
                        headers={"User-Agent": self.user_agent},
                        timeout=10,
                        follow_redirects=True,
                    )
                    if resp.status_code == 200:
                        parser.parse(resp.text.splitlines())
                    else:
                        # No robots.txt (404) implies allow; 403/429 implies conservative disallow
                        parser.parse(["User-agent: *", "Disallow: /"] if resp.status_code in {403, 429} else [])
                except Exception as exc:
                    logger.warning(
                        "Failed to fetch robots.txt; failing closed for web crawl",
                        extra={"stage": "ingestion", "extra_data": {"robots_url": robots_url, "error": str(exc)}},
                    )
                    return False
            self._robots_cache[domain] = parser

        return parser.can_fetch(self.user_agent, url)

    def fetch_url(self, url: str) -> bytes:
        if not self.is_url_allowed(url):
            raise PermissionError(f"Robots.txt or allow-list disallows crawling: {url}")
        domain = urlparse(url).netloc
        self.rate_limiter.wait(domain, self.delay_sec)
        resp = httpx.get(
            url,
            headers={"User-Agent": self.user_agent},
            timeout=self.settings.crawler_timeout_sec,
            follow_redirects=True,
        )
        resp.raise_for_status()
        return resp.content

    def store_document(
        self,
        session: Session,
        *,
        policy_id: str,
        policy_title: str,
        policy_topic: str,
        source_url: str,
        source_type: str,
        doc_format: str,
        raw_bytes: bytes,
        effective_date: str | None = None,
        robots_allowed: bool = True,
        metadata: dict[str, Any] | None = None,
    ) -> StoreResult:
        return persist_raw_document(
            session,
            self.object_store,
            payer=self.payer_code,
            policy_id=policy_id,
            policy_title=policy_title,
            policy_topic=policy_topic,
            source_url=source_url,
            source_type=source_type,
            doc_format=doc_format,
            raw_bytes=raw_bytes,
            effective_date=effective_date,
            robots_allowed=robots_allowed,
            metadata=metadata,
        )

    @abstractmethod
    def crawl(self, session: Session, topics: list[str] | None = None) -> list[StoreResult]:
        """Execute crawl/ingest for the configured payer and return StoreResults."""
