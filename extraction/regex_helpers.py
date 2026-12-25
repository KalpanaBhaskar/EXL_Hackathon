"""Deterministic regex code extraction and cross-checking against LLM output."""

from __future__ import annotations

import re

# Valid CPT (5 digits, excluding obvious years/zip-like boilerplate) & HCPCS Level II (letter + 4 digits)
HCPCS_REGEX = re.compile(r"\b([A-CEGHJ-NP-V][0-9]{4})\b")
CPT_CONTEXT_REGEX = re.compile(
    r"(?:CPT|HCPCS|code[s]?|procedure[s]?|bill(?:ed|ing)?|\(|,|/|\|)\s*([0-9]{5})\b",
    re.IGNORECASE,
)
# Standalone 5-digit code heuristic strictly in clinical ranges (00100-99499) excluding years
ICD10_REGEX = re.compile(r"\b([A-TV-Z][0-9][0-9AB]\.[0-9A-TV-Z]{1,4})\b")

# Ignore common non-code 5-char tokens that match HCPCS pattern
HCPCS_STOPWORDS = {"C1900"}


def extract_cpt_hcpcs_regex(text: str, known_codes: set[str] | None = None) -> list[str]:
    found: set[str] = set()
    for m in HCPCS_REGEX.finditer(text.upper()):
        code = m.group(1)
        if code not in HCPCS_STOPWORDS:
            if known_codes is None or code in known_codes or code[0] in {"A", "E", "G", "J", "K", "L", "Q", "S"}:
                found.add(code)

    for m in CPT_CONTEXT_REGEX.finditer(text):
        code = m.group(1)
        num = int(code)
        if 100 <= num <= 99499 and not (1990 <= num <= 2035):
            found.add(code)

    if known_codes:
        for code in known_codes:
            if re.search(rf"\b{re.escape(code)}\b", text.upper()):
                found.add(code.upper())

    return sorted(found)


def extract_icd10_regex(text: str) -> list[str]:
    return sorted({m.group(1).upper() for m in ICD10_REGEX.finditer(text.upper())})


def compute_code_agreement(llm_codes: list[str], regex_codes: list[str]) -> float:
    """Compute Jaccard/recall-balanced agreement between LLM-extracted and regex-extracted codes."""
    a = {c.upper().strip() for c in llm_codes if c}
    b = {c.upper().strip() for c in regex_codes if c}
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.5  # One method missed codes; signal moderate uncertainty rather than hard 0
    return len(a & b) / len(a | b)
