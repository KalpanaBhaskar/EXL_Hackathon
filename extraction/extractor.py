"""End-to-end extraction pipeline with source enforcement, regex cross-check, and hallucination gate."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from common.config import Settings, get_settings
from common.db import ExtractedRecordORM, RawDocumentORM, RefHCPCSCodeORM
from common.hashing import sha256_text
from common.logging_utils import get_logger
from common.models import CoverageDecision, ExtractedPolicyRecord, SectionChunk, SourceCitation, validate_against_schema
from extraction.llm_client import GeminiFlashClient, HallucinationCheckPayload, LLMExtractionPayload
from extraction.regex_helpers import compute_code_agreement, extract_cpt_hcpcs_regex, extract_icd10_regex
from normalization.reference_data.load_icd10 import validate_icd10_codes

logger = get_logger(__name__)

PROMPT_VERSION = "v1.0"
PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"


def load_prompt(filename: str) -> str:
    return (PROMPTS_DIR / filename).read_text(encoding="utf-8")


def _clean_cpt_list(codes: list[str]) -> list[str]:
    valid: list[str] = []
    for c in codes:
        cu = c.strip().upper()
        if re.match(r"^[A-Z0-9]{5}$", cu) and cu not in valid:
            valid.append(cu)
    return sorted(valid)


def _clean_icd10_list(codes: list[str]) -> list[str]:
    valid: list[str] = []
    for c in codes:
        cu = c.strip().upper()
        if re.match(r"^[A-TV-Z][0-9][0-9AB](\.[0-9A-TV-Z]{1,4})?$", cu) and cu not in valid:
            valid.append(cu)
    return sorted(valid)


def compute_composite_confidence(
    *,
    model_confidence: float,
    hallucination_passed: bool,
    cpt_agreement: float,
    icd10_agreement: float,
    icd10_fy2026_valid_ratio: float,
    has_source: bool,
) -> float:
    """Weighted deterministic confidence score combining model, gate, regex, and CDC FY2026 checks."""
    if not has_source:
        return 0.0
    score = (
        0.35 * max(0.0, min(1.0, model_confidence))
        + 0.25 * (1.0 if hallucination_passed else 0.2)
        + 0.15 * cpt_agreement
        + 0.15 * icd10_agreement
        + 0.10 * icd10_fy2026_valid_ratio
    )
    return round(max(0.0, min(1.0, score)), 4)


def _select_best_chunk(chunks: list[SectionChunk]) -> SectionChunk:
    """Select primary coverage/criteria chunk for single-record citation anchoring."""
    if not chunks:
        raise ValueError("Cannot extract from document with zero chunks.")
    priority_terms = ("indications", "coverage", "criteria", "medical necessity", "limitations", "decision")
    best = chunks[0]
    best_score = -1
    for ch in chunks:
        heading_l = ch.section_heading.lower()
        score = sum(3 for t in priority_terms if t in heading_l) + min(len(ch.text) // 400, 3)
        if score > best_score:
            best_score = score
            best = ch
    return best


def _build_full_policy_context(chunks: list[SectionChunk], max_chars: int = 12000) -> str:
    parts: list[str] = []
    used = 0
    for ch in chunks:
        snippet = f"### {ch.section_heading} (page {ch.page_number or 1})\n{ch.text}"
        if used + len(snippet) > max_chars:
            remaining = max_chars - used
            if remaining > 200:
                parts.append(snippet[:remaining])
            break
        parts.append(snippet)
        used += len(snippet) + 2
    return "\n\n".join(parts)


def extract_policy_document(
    session: Session,
    doc: RawDocumentORM,
    chunks: list[SectionChunk],
    *,
    llm_client: GeminiFlashClient | None = None,
    settings: Settings | None = None,
    run_hallucination_gate: bool = True,
    force: bool = False,
) -> ExtractedRecordORM:
    """Extract, verify, validate, and store one structured ExtractedRecordORM per policy document."""
    cfg = settings or get_settings()
    client = llm_client or GeminiFlashClient(cfg)

    deterministic_record_id = f"rec__{doc.doc_id}"
    existing = session.get(ExtractedRecordORM, deterministic_record_id)
    if existing is not None and not force:
        return existing

    # Mandatory source check (Section 10): quarantine documents with no parsed chunks
    if not chunks:
        quarantine = ExtractedRecordORM(
            record_id=deterministic_record_id,
            payer=doc.payer,
            policy_id=doc.policy_id,
            policy_title=doc.policy_title,
            policy_topic=doc.policy_topic,
            effective_date=doc.effective_date,
            version_hash=doc.content_hash,
            superseded_by=doc.superseded_by,
            service_description="Quarantined: no source chunks available.",
            cpt_hcpcs_codes=[],
            icd10_diagnosis_codes=[],
            coverage_decision=CoverageDecision.INVESTIGATIONAL.value,
            clinical_criteria_summary="Quarantined due to missing source text.",
            prior_auth_required=False,
            source_json={},
            extraction_confidence=0.0,
            hallucination_check_passed=False,
            needs_human_review=True,
            review_status="quarantined",
            quarantine_reason="Mandatory source citation block could not be populated (0 parsed chunks).",
            extraction_model="none",
            extraction_mode="quarantined",
        )
        session.merge(quarantine)
        session.commit()
        return quarantine

    primary_chunk = _select_best_chunk(chunks)
    combined_text = _build_full_policy_context(chunks)

    known_hcpcs = {r.code.upper() for r in session.query(RefHCPCSCodeORM).all()}
    regex_cpts = extract_cpt_hcpcs_regex(combined_text, known_codes=known_hcpcs)
    regex_icds = extract_icd10_regex(combined_text)

    ext_prompt = (
        f"{load_prompt('extraction_prompt.md')}\n\n"
        f"## Document Metadata\n"
        f"- Payer: {doc.payer}\n"
        f"- Policy ID: {doc.policy_id}\n"
        f"- Title: {doc.policy_title}\n"
        f"- Topic: {doc.policy_topic}\n"
        f"- Metadata Effective Date: {doc.effective_date or 'unknown'}\n\n"
        f"## Policy Text\n{combined_text}"
    )

    ext_res = client.generate_structured(
        session,
        stage="extraction",
        model_name=cfg.gemini_extraction_model,
        prompt_version=PROMPT_VERSION,
        prompt=ext_prompt,
        response_schema=LLMExtractionPayload,
        doc_id=doc.doc_id,
    )
    payload: LLMExtractionPayload = ext_res.payload

    clean_cpts = _clean_cpt_list(payload.cpt_hcpcs_codes)
    clean_icds = _clean_icd10_list(payload.icd10_diagnosis_codes)

    # Validate ICD-10-CM codes against real loaded FY2026 CDC reference table
    icd_validation = validate_icd10_codes(session, clean_icds)
    if clean_icds:
        valid_count = sum(1 for v in icd_validation.values() if v["valid_fy2026"])
        icd_valid_ratio = valid_count / len(clean_icds)
    else:
        icd_valid_ratio = 1.0

    cpt_agreement = compute_code_agreement(clean_cpts, regex_cpts)
    icd_agreement = compute_code_agreement(clean_icds, regex_icds)

    # Second-pass hallucination check gate (cheaper Gemini Flash-Lite model)
    hallucination_passed = True
    hallucination_notes: list[str] = []
    if run_hallucination_gate:
        verify_prompt = (
            f"{load_prompt('hallucination_check_prompt.md')}\n\n"
            f"## Extracted Record\n{json.dumps(payload.model_dump(mode='json'), indent=2)}\n\n"
            f"## Source Policy Text\n{combined_text}"
        )
        ver_res = client.generate_structured(
            session,
            stage="hallucination_check",
            model_name=cfg.gemini_verify_model,
            prompt_version=PROMPT_VERSION,
            prompt=verify_prompt,
            response_schema=HallucinationCheckPayload,
            doc_id=doc.doc_id,
        )
        ver_payload: HallucinationCheckPayload = ver_res.payload
        hallucination_passed = bool(ver_payload.passed)
        hallucination_notes = list(ver_payload.contradictions)

    confidence = compute_composite_confidence(
        model_confidence=payload.model_confidence,
        hallucination_passed=hallucination_passed,
        cpt_agreement=cpt_agreement,
        icd10_agreement=icd_agreement,
        icd10_fy2026_valid_ratio=icd_valid_ratio,
        has_source=True,
    )

    needs_review = (not hallucination_passed) or (confidence < cfg.min_extraction_confidence)
    effective_date = payload.effective_date or doc.effective_date
    if effective_date and not re.match(r"^\d{4}-\d{2}-\d{2}$", effective_date):
        effective_date = doc.effective_date

    source = SourceCitation(
        doc_id=doc.doc_id,
        section_heading=primary_chunk.section_heading,
        page_number=primary_chunk.page_number or 1,
        char_offset_start=primary_chunk.char_offset_start,
        char_offset_end=primary_chunk.char_offset_end,
        excerpt_hash=primary_chunk.excerpt_hash or sha256_text(primary_chunk.text),
    )

    contract_record = ExtractedPolicyRecord(
        record_id=deterministic_record_id,
        payer=doc.payer,
        policy_id=doc.policy_id,
        policy_title=doc.policy_title,
        policy_topic=doc.policy_topic,
        effective_date=effective_date,
        version_hash=doc.content_hash,
        superseded_by=doc.superseded_by,
        service_description=payload.service_description.strip(),
        cpt_hcpcs_codes=clean_cpts,
        icd10_diagnosis_codes=clean_icds,
        coverage_decision=CoverageDecision(payload.coverage_decision),
        clinical_criteria_summary=payload.clinical_criteria_summary.strip(),
        prior_auth_required=bool(payload.prior_auth_required),
        frequency_limits=payload.frequency_limits,
        modifier_rules=payload.modifier_rules,
        bundling_notes=payload.bundling_notes,
        source=source,
        extraction_confidence=confidence,
        hallucination_check_passed=hallucination_passed,
        needs_human_review=needs_review,
        reviewed_by=None,
        reviewed_at=None,
    )
    validate_against_schema(contract_record)

    # Mark superseded_by on older extracted records of the same policy_id
    older_recs = (
        session.query(ExtractedRecordORM)
        .filter(
            ExtractedRecordORM.policy_id == doc.policy_id,
            ExtractedRecordORM.record_id != deterministic_record_id,
            ExtractedRecordORM.superseded_by.is_(None),
        )
        .all()
    )
    if doc.is_current:
        for old_r in older_recs:
            old_r.superseded_by = deterministic_record_id

    review_status = "pending" if needs_review else "approved"
    quarantine_reason = "; ".join(hallucination_notes) if hallucination_notes else None

    orm_row = ExtractedRecordORM(
        record_id=contract_record.record_id,
        payer=contract_record.payer,
        policy_id=contract_record.policy_id,
        policy_title=contract_record.policy_title,
        policy_topic=contract_record.policy_topic,
        effective_date=contract_record.effective_date,
        version_hash=contract_record.version_hash,
        superseded_by=contract_record.superseded_by,
        service_description=contract_record.service_description,
        cpt_hcpcs_codes=contract_record.cpt_hcpcs_codes,
        icd10_diagnosis_codes=contract_record.icd10_diagnosis_codes,
        coverage_decision=contract_record.coverage_decision.value,
        clinical_criteria_summary=contract_record.clinical_criteria_summary,
        prior_auth_required=contract_record.prior_auth_required,
        frequency_limits=contract_record.frequency_limits,
        modifier_rules=contract_record.modifier_rules,
        bundling_notes=contract_record.bundling_notes,
        source_json=contract_record.source.model_dump(mode="json"),
        extraction_confidence=contract_record.extraction_confidence,
        hallucination_check_passed=contract_record.hallucination_check_passed,
        needs_human_review=contract_record.needs_human_review,
        review_status=review_status,
        quarantine_reason=quarantine_reason,
        reviewed_by=None,
        reviewed_at=None,
        extraction_model=ext_res.model_name,
        extraction_mode="cache" if ext_res.cache_hit else "gemini_flash",
    )
    session.merge(orm_row)
    session.commit()

    logger.info(
        "Extracted policy record",
        extra={
            "stage": "extraction",
            "extra_data": {
                "record_id": orm_row.record_id,
                "payer": orm_row.payer,
                "confidence": orm_row.extraction_confidence,
                "hallucination_passed": orm_row.hallucination_check_passed,
                "needs_human_review": orm_row.needs_human_review,
                "cache_hit": ext_res.cache_hit,
            },
        },
    )
    return session.get(ExtractedRecordORM, orm_row.record_id)
