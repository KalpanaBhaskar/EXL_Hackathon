"""Deterministic per-field diff rules matching Section 9 of the design specification."""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any


def _tokenize(text: str | None) -> list[str]:
    if not text:
        return []
    stop = {"the", "and", "for", "with", "that", "this", "are", "when", "from", "not", "or", "of", "to", "in", "on", "a", "an", "be", "is"}
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in stop and len(t) > 1]


def diff_boolean(val_a: bool | None, val_b: bool | None) -> dict[str, Any]:
    if val_a is None or val_b is None:
        return {"type": "exact", "a": val_a, "b": val_b, "mismatch": False, "comparable": False}
    return {"type": "exact", "a": bool(val_a), "b": bool(val_b), "mismatch": bool(val_a) != bool(val_b), "comparable": True}


def diff_categorical(val_a: str | None, val_b: str | None) -> dict[str, Any]:
    na = (val_a or "").strip().lower()
    nb = (val_b or "").strip().lower()
    if not na or not nb:
        return {"type": "exact", "a": val_a, "b": val_b, "mismatch": False, "comparable": False}
    return {"type": "exact", "a": na, "b": nb, "mismatch": na != nb, "comparable": True}


def diff_set(codes_a: list[str] | None, codes_b: list[str] | None, threshold: float = 0.8) -> dict[str, Any]:
    a = {c.strip().upper() for c in (codes_a or []) if c}
    b = {c.strip().upper() for c in (codes_b or []) if c}
    union = a | b
    overlap = (len(a & b) / len(union)) if union else 1.0
    return {
        "type": "jaccard_set",
        "jaccard_overlap": round(overlap, 4),
        "only_in_a": sorted(a - b),
        "only_in_b": sorted(b - a),
        "shared": sorted(a & b),
        "mismatch": overlap < threshold if union else False,
    }


def cosine_similarity_text(text_a: str | None, text_b: str | None) -> float:
    ca = Counter(_tokenize(text_a))
    cb = Counter(_tokenize(text_b))
    if not ca and not cb:
        return 1.0
    if not ca or not cb:
        return 0.0
    common = set(ca.keys()) & set(cb.keys())
    dot = sum(ca[t] * cb[t] for t in common)
    na = math.sqrt(sum(v * v for v in ca.values()))
    nb = math.sqrt(sum(v * v for v in cb.values()))
    return (dot / (na * nb)) if na and nb else 0.0


def diff_text(text_a: str | None, text_b: str | None, threshold: float = 0.6) -> dict[str, Any]:
    a_present = bool((text_a or "").strip())
    b_present = bool((text_b or "").strip())
    if not a_present and not b_present:
        return {"type": "text_similarity", "similarity": 1.0, "mismatch": False, "needs_manual_review": False}
    if a_present != b_present:
        return {"type": "text_similarity", "similarity": 0.0, "mismatch": True, "needs_manual_review": True, "a": text_a, "b": text_b}
    sim = cosine_similarity_text(text_a, text_b)
    return {
        "type": "text_similarity",
        "similarity": round(sim, 4),
        "mismatch": sim < threshold,
        "needs_manual_review": sim < threshold,
        "a": text_a,
        "b": text_b,
    }
