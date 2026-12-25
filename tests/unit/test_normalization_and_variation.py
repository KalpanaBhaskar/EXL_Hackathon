"""Unit tests for Phase 7 normalization and deterministic variation engine."""

from __future__ import annotations

from pathlib import Path

from common.db import ExtractedRecordORM, RawDocumentORM, VariationFindingORM, get_session_factory
from common.hashing import sha256_text
from normalization.service_mapper import resolve_canonical_service_key, run_normalization
from variation_engine.diff_rules import diff_boolean, diff_set, diff_text
from variation_engine.engine import (
    _deduplicate_commercial_records,
    compare_policy_dicts,
    run_variation_engine,
)


def test_canonical_service_mapping_identical_cpts() -> None:
    k1 = resolve_canonical_service_key(["43644", "43775"], "bariatric_surgery")
    k2 = resolve_canonical_service_key(["43775"], "obesity_surgery")
    assert k1 == k2 == "BARIATRIC_SURGERY_PRIMARY"


def test_diff_rules_and_severity_scoring() -> None:
    assert diff_boolean(True, False)["mismatch"] is True
    assert diff_set(["E66.01", "Z68.41"], ["E66.01"])["jaccard_overlap"] == 0.5
    assert diff_text("BMI 35 comorbidity", "BMI 35 comorbidity")["similarity"] == 1.0

    aligned = compare_policy_dicts(
        {
            "coverage_decision": "covered",
            "prior_auth_required": False,
            "frequency_limits": "Annual",
            "icd10_diagnosis_codes": ["Z12.31"],
            "modifier_rules": None,
            "clinical_criteria_summary": "Annual preventive mammography for age 40 plus",
        },
        {
            "coverage_decision": "covered",
            "prior_auth_required": False,
            "frequency_limits": "Annual",
            "icd10_diagnosis_codes": ["Z12.31"],
            "modifier_rules": None,
            "clinical_criteria_summary": "Annual preventive mammography for age 40 plus",
        },
    )
    assert aligned["severity_score"] == 1
    assert aligned["weighted_risk_points"] == 0.0

    critical = compare_policy_dicts(
        {
            "coverage_decision": "covered_with_criteria",
            "prior_auth_required": False,
            "frequency_limits": "12 visits in 90 days",
            "icd10_diagnosis_codes": ["M54.50", "M54.59"],
            "modifier_rules": None,
            "clinical_criteria_summary": "Covered for chronic low back pain lasting 12 weeks",
        },
        {
            "coverage_decision": "not_covered",
            "prior_auth_required": True,
            "frequency_limits": None,
            "icd10_diagnosis_codes": ["M54.50"],
            "modifier_rules": None,
            "clinical_criteria_summary": "Excluded under standard commercial plans",
        },
    )
    assert critical["severity_score"] == 5
    assert "coverage_decision" in critical["mismatched_fields"]
    assert "prior_auth_required" in critical["mismatched_fields"]


def test_pending_review_records_excluded_from_variation(tmp_path: Path) -> None:
    sf = get_session_factory(f"sqlite:///{(tmp_path / 'var.db').as_posix()}")
    h = sha256_text("x")
    with sf() as session:
        session.add(
            ExtractedRecordORM(
                record_id="r_uhc",
                payer="UHC",
                policy_id="UHC-1",
                policy_title="Bariatric",
                policy_topic="bariatric_surgery",
                version_hash=h,
                service_description="Bypass",
                cpt_hcpcs_codes=["43644"],
                icd10_diagnosis_codes=["E66.01"],
                coverage_decision="covered_with_criteria",
                clinical_criteria_summary="BMI 35",
                prior_auth_required=True,
                source_json={"doc_id": "d1", "section_heading": "S", "page_number": 1, "char_offset_start": 0, "char_offset_end": 10, "excerpt_hash": h},
                extraction_confidence=0.95,
                hallucination_check_passed=True,
                needs_human_review=False,
                review_status="approved",
            )
        )
        session.add(
            ExtractedRecordORM(
                record_id="r_bad",
                payer="AETNA",
                policy_id="AET-1",
                policy_title="Bariatric",
                policy_topic="bariatric_surgery",
                version_hash=h,
                service_description="Bypass",
                cpt_hcpcs_codes=["43644"],
                icd10_diagnosis_codes=["E66.01"],
                coverage_decision="not_covered",
                clinical_criteria_summary="Unverified",
                prior_auth_required=False,
                source_json={"doc_id": "d2", "section_heading": "S", "page_number": 1, "char_offset_start": 0, "char_offset_end": 10, "excerpt_hash": h},
                extraction_confidence=0.40,
                hallucination_check_passed=False,
                needs_human_review=True,
                review_status="pending",
            )
        )
        session.commit()

        run_normalization(session)
        stats = run_variation_engine(session, include_unreviewed=False)
        assert stats["payer_vs_medicare"] == 1
        assert stats["payer_vs_payer"] == 0  # pending AETNA record excluded!
        assert session.query(VariationFindingORM).count() == 1


def test_live_payer_record_is_preferred_over_fixture_duplicate(tmp_path: Path) -> None:
    sf = get_session_factory(f"sqlite:///{(tmp_path / 'var.db').as_posix()}")
    h = sha256_text("x")
    with sf() as session:
        session.add_all(
            [
                RawDocumentORM(
                    doc_id="fixture-doc",
                    payer="UHC",
                    policy_id="UHC-FIXTURE",
                    policy_title="Fixture",
                    policy_topic="bariatric_surgery",
                    source_url="https://example.org/fixture",
                    source_type="benchmark_fixture",
                    doc_format="html",
                    storage_path="fixtures/fixture.html",
                    content_hash=h,
                ),
                RawDocumentORM(
                    doc_id="live-doc",
                    payer="UHC",
                    policy_id="UHC-LIVE",
                    policy_title="Live",
                    policy_topic="bariatric_surgery",
                    source_url="https://www.uhcprovider.com/live.pdf",
                    source_type="live_payer_web",
                    doc_format="pdf",
                    storage_path="live/live.pdf",
                    content_hash=h,
                    metadata_json={"is_real_live_source": True},
                ),
            ]
        )
        fixture = ExtractedRecordORM(
            record_id="r_fixture",
            payer="UHC",
            policy_id="UHC-FIXTURE",
            policy_title="Fixture",
            policy_topic="bariatric_surgery",
            version_hash=h,
            service_description="Fixture bypass",
            cpt_hcpcs_codes=["43644"],
            icd10_diagnosis_codes=["E66.01"],
            coverage_decision="covered_with_criteria",
            clinical_criteria_summary="Fixture",
            prior_auth_required=True,
            source_json={"doc_id": "fixture-doc", "section_heading": "S", "char_offset_start": 0, "char_offset_end": 10, "excerpt_hash": h},
            extraction_confidence=1.0,
            hallucination_check_passed=True,
            needs_human_review=False,
            review_status="approved",
        )
        live = ExtractedRecordORM(
            record_id="r_live",
            payer="UHC",
            policy_id="UHC-LIVE",
            policy_title="Live",
            policy_topic="bariatric_surgery",
            version_hash=h,
            service_description="Live bypass",
            cpt_hcpcs_codes=["43644"],
            icd10_diagnosis_codes=["E66.01"],
            coverage_decision="covered_with_criteria",
            clinical_criteria_summary="Live",
            prior_auth_required=False,
            source_json={"doc_id": "live-doc", "section_heading": "S", "char_offset_start": 0, "char_offset_end": 10, "excerpt_hash": h},
            extraction_confidence=0.90,
            hallucination_check_passed=True,
            needs_human_review=False,
            review_status="approved",
        )
        session.add_all([fixture, live])
        session.commit()

        selected = _deduplicate_commercial_records(session, [fixture, live])
        assert len(selected) == 1
        assert selected[0].record_id == "r_live"
