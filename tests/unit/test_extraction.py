"""Unit tests for Phase 5 extraction, caching, budget breaker, quarantine, and hallucination gate."""

from __future__ import annotations

from pathlib import Path

import pytest

from common.config import Settings
from common.db import ExtractedRecordORM, LLMUsageLedgerORM, RawDocumentORM, get_session_factory
from common.hashing import sha256_text
from common.models import SectionChunk, validate_against_schema
from extraction.extractor import extract_policy_document
from extraction.llm_client import (
    BudgetExceededError,
    GeminiFlashClient,
    HallucinationCheckPayload,
    LLMExtractionPayload,
)
from extraction.regex_helpers import compute_code_agreement, extract_cpt_hcpcs_regex, extract_icd10_regex
from normalization.reference_data.load_hcpcs import load_hcpcs_reference


class StubGeminiClient(GeminiFlashClient):
    def __init__(self, settings: Settings, hallucination_pass: bool = True) -> None:
        super().__init__(settings)
        self.calls = 0
        self.hallucination_pass = hallucination_pass

    def _invoke_gemini(self, *, model_name: str, prompt: str, response_schema: type):
        self.calls += 1
        if response_schema is LLMExtractionPayload:
            return (
                LLMExtractionPayload(
                    service_description="Laparoscopic bariatric weight-loss surgery.",
                    effective_date="2025-01-01",
                    cpt_hcpcs_codes=["43644", "43775"],
                    icd10_diagnosis_codes=["E66.01", "Z68.41"],
                    coverage_decision="covered_with_criteria",
                    clinical_criteria_summary="BMI >= 35 with obesity-related comorbidity and supervised diet.",
                    prior_auth_required=True,
                    frequency_limits="One procedure per lifetime.",
                    modifier_rules=None,
                    bundling_notes=None,
                    model_confidence=0.92,
                ),
                400,
                150,
            )
        return (
            HallucinationCheckPayload(
                passed=self.hallucination_pass,
                contradictions=[] if self.hallucination_pass else ["PA requirement not stated in text"],
                reasoning="Checked claims against source chunk.",
            ),
            250,
            60,
        )


def _make_doc_and_chunk():
    text = "Coverage Criteria\nCPT 43644 and 43775 covered for E66.01, Z68.41 when BMI >= 35 with prior authorization."
    doc = RawDocumentORM(
        doc_id="UHC-BAR-001__v1__abcd1234",
        payer="UHC",
        policy_id="UHC-BAR-001",
        policy_title="Bariatric Surgery",
        policy_topic="bariatric_surgery",
        source_url="https://example.org/uhc-bar",
        source_type="benchmark_fixture",
        doc_format="html",
        storage_path="UHC/UHC-BAR-001/abcd.html",
        content_hash=sha256_text(text),
        effective_date="2025-01-01",
        version_number=1,
        is_current=True,
    )
    chunk = SectionChunk(
        chunk_id="c1",
        doc_id=doc.doc_id,
        section_heading="Coverage Criteria",
        page_number=1,
        char_offset_start=0,
        char_offset_end=len(text),
        text=text,
        excerpt_hash=sha256_text(text),
    )
    return doc, chunk


def test_regex_helpers() -> None:
    text = "Bill CPT 43644, 43775 or G0399 for diagnosis E66.01 and Z68.41 in 2026."
    cpts = extract_cpt_hcpcs_regex(text, known_codes={"43644", "43775", "G0399"})
    icds = extract_icd10_regex(text)
    assert cpts == ["43644", "43775", "G0399"]
    assert icds == ["E66.01", "Z68.41"]
    assert compute_code_agreement(["43644", "43775"], ["43644", "43775"]) == 1.0


def test_extraction_caching_and_schema_compliance(tmp_path: Path) -> None:
    db_url = f"sqlite:///{(tmp_path / 'ext.db').as_posix()}"
    cfg = Settings(database_url=db_url, llm_cache_enabled=True, llm_monthly_token_budget=100000)
    stub = StubGeminiClient(cfg, hallucination_pass=True)
    sf = get_session_factory(db_url)
    doc, chunk = _make_doc_and_chunk()
    with sf() as session:
        load_hcpcs_reference(session)
        session.add(doc)
        session.commit()

        rec = extract_policy_document(session, doc, [chunk], llm_client=stub, settings=cfg)
        assert stub.calls == 2  # extraction + hallucination check
        assert rec.hallucination_check_passed is True
        assert rec.needs_human_review is False
        validate_against_schema(rec.to_schema_dict())

        # Re-run with force=True should hit cache (0 new API calls!)
        rec2 = extract_policy_document(session, doc, [chunk], llm_client=stub, settings=cfg, force=True)
        assert stub.calls == 2
        assert rec2.extraction_mode == "cache"
        assert session.query(LLMUsageLedgerORM).filter_by(cache_hit=True).count() >= 1


def test_hallucination_gate_flags_review(tmp_path: Path) -> None:
    db_url = f"sqlite:///{(tmp_path / 'hal.db').as_posix()}"
    cfg = Settings(database_url=db_url, llm_cache_enabled=False, llm_monthly_token_budget=100000)
    stub = StubGeminiClient(cfg, hallucination_pass=False)
    sf = get_session_factory(db_url)
    doc, chunk = _make_doc_and_chunk()
    with sf() as session:
        session.add(doc)
        session.commit()
        rec = extract_policy_document(session, doc, [chunk], llm_client=stub, settings=cfg)
        assert rec.hallucination_check_passed is False
        assert rec.needs_human_review is True
        assert rec.review_status == "pending"
        assert "PA requirement" in (rec.quarantine_reason or "")


def test_missing_source_quarantined_and_budget_breaker(tmp_path: Path) -> None:
    db_url = f"sqlite:///{(tmp_path / 'q.db').as_posix()}"
    cfg = Settings(database_url=db_url, llm_cache_enabled=False, llm_monthly_token_budget=1)
    stub = StubGeminiClient(cfg)
    sf = get_session_factory(db_url)
    doc, chunk = _make_doc_and_chunk()
    with sf() as session:
        session.add(doc)
        session.commit()
        q_rec = extract_policy_document(session, doc, [], llm_client=stub, settings=cfg)
        assert q_rec.review_status == "quarantined"
        assert q_rec.extraction_confidence == 0.0

        # Exceed budget on second chunk call
        with pytest.raises(BudgetExceededError):
            extract_policy_document(session, doc, [chunk], llm_client=stub, settings=cfg, force=True)
            # First call succeeds (860 tokens > budget 1), second triggers breaker!
            stub.generate_structured(
                session,
                stage="extraction",
                model_name="gemini-2.5-flash",
                prompt_version="v1.0",
                prompt="another prompt",
                response_schema=LLMExtractionPayload,
            )
