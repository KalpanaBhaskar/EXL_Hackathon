"""Pydantic domain models and JSON Schema enforcement matching extraction/schema.json."""

from __future__ import annotations

import json
import uuid
from enum import Enum
from pathlib import Path
from typing import Any

import jsonschema
from pydantic import BaseModel, ConfigDict, Field, field_validator

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "extraction" / "schema.json"


class CoverageDecision(str, Enum):
    COVERED = "covered"
    NOT_COVERED = "not_covered"
    COVERED_WITH_CRITERIA = "covered_with_criteria"
    INVESTIGATIONAL = "investigational"


class SourceCitation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    doc_id: str = Field(..., min_length=1)
    section_heading: str = Field(..., min_length=1)
    page_number: int | None = Field(default=None, ge=1)
    char_offset_start: int = Field(..., ge=0)
    char_offset_end: int = Field(..., ge=0)
    excerpt_hash: str = Field(..., pattern=r"^[a-f0-9]{64}$")

    @field_validator("char_offset_end")
    @classmethod
    def end_not_before_start(cls, v: int, info: Any) -> int:
        start = info.data.get("char_offset_start", 0)
        if v < start:
            raise ValueError("char_offset_end must be >= char_offset_start")
        return v


class ExtractedPolicyRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    record_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    payer: str = Field(..., min_length=1)
    policy_id: str = Field(..., min_length=1)
    policy_title: str = Field(..., min_length=1)
    policy_topic: str = Field(..., min_length=1)
    effective_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    version_hash: str = Field(..., pattern=r"^[a-f0-9]{64}$")
    superseded_by: str | None = None

    service_description: str
    cpt_hcpcs_codes: list[str] = Field(default_factory=list)
    icd10_diagnosis_codes: list[str] = Field(default_factory=list)

    coverage_decision: CoverageDecision
    clinical_criteria_summary: str
    prior_auth_required: bool
    frequency_limits: str | None = None
    modifier_rules: str | None = None
    bundling_notes: str | None = None

    source: SourceCitation

    extraction_confidence: float = Field(..., ge=0.0, le=1.0)
    hallucination_check_passed: bool
    needs_human_review: bool
    reviewed_by: str | None = None
    reviewed_at: str | None = None

    @field_validator("cpt_hcpcs_codes")
    @classmethod
    def normalize_cpt_codes(cls, codes: list[str]) -> list[str]:
        seen: list[str] = []
        for raw in codes:
            cleaned = raw.strip().upper()
            if cleaned and cleaned not in seen:
                seen.append(cleaned)
        return sorted(seen)

    @field_validator("icd10_diagnosis_codes")
    @classmethod
    def normalize_icd10_codes(cls, codes: list[str]) -> list[str]:
        seen: list[str] = []
        for raw in codes:
            cleaned = raw.strip().upper()
            if cleaned and cleaned not in seen:
                seen.append(cleaned)
        return sorted(seen)


class CanonicalService(BaseModel):
    canonical_service_key: str
    cpt_hcpcs_codes: list[str]
    topic: str
    medicare_ncd_lcd_id: str | None = None
    medicare_coverage_summary: str = ""


class SectionChunk(BaseModel):
    """Citation-bounded chunk emitted by the parsing stage."""

    chunk_id: str
    doc_id: str
    section_heading: str
    page_number: int | None = None
    char_offset_start: int
    char_offset_end: int
    text: str
    excerpt_hash: str
    table_count: int = 0


def load_extraction_json_schema() -> dict[str, Any]:
    with SCHEMA_PATH.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def validate_against_schema(record: dict[str, Any] | ExtractedPolicyRecord) -> None:
    """Validate a record dict or model strictly against extraction/schema.json."""
    schema = load_extraction_json_schema()
    payload = record.model_dump(mode="json") if isinstance(record, ExtractedPolicyRecord) else record
    jsonschema.validate(instance=payload, schema=schema)
