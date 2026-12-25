"""Deterministic hashing helpers for content deduplication, citations, and LLM caching."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def normalized_text_hash(text: str) -> str:
    """Hash text after normalizing whitespace so trivial formatting diffs don't trigger re-extraction."""
    collapsed = re.sub(r"\s+", " ", text).strip()
    return sha256_text(collapsed)


def sha256_json(obj: Any) -> str:
    canonical = json.dumps(obj, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return sha256_text(canonical)
