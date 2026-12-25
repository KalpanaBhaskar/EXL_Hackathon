"""Unit tests for Phase 6 validation (Cohen's kappa, field-level scorer, regression gate, review queue)."""

from __future__ import annotations

from pathlib import Path

from common.db import ExtractedRecordORM, ParsedChunkORM, get_session_factory
from common.hashing import sha256_text
from validation.review_queue import list_review_queue, submit_review_decision
from validation.scorer import (
    check_citation_resolvable,
    check_regression_gate,
    cohens_kappa,
    rouge_l_f1,
    score_predictions_against_gold,
)


def test_cohens_kappa_and_rouge() -> None:
    assert cohens_kappa(["a", "b", "a", "b"], ["a", "b", "a", "b"]) == 1.0
    assert cohens_kappa(["a", "a", "b", "b"], ["a", "b", "b", "b"]) > 0.0
    assert rouge_l_f1("BMI 35 with comorbidity required", "BMI >= 35 with comorbidity is required") > 0.7


def test_field_level_scorer_and_regression_gate() -> None:
    gold = [
        {
            "policy_id": "P1",
            "cpt_hcpcs_codes": ["43644", "43775"],
            "icd10_diagnosis_codes": ["E66.01"],
            "coverage_decision": "covered_with_criteria",
            "prior_auth_required": True,
            "clinical_criteria_summary": "BMI >= 35 with comorbidity",
            "service_description": "Bariatric bypass",
            "modifier_rules": None,
        }
    ]
    pred_good = {
        "P1": {
            "cpt_hcpcs_codes": ["43644", "43775"],
            "icd10_diagnosis_codes": ["E66.01"],
            "coverage_decision": "covered_with_criteria",
            "prior_auth_required": True,
            "clinical_criteria_summary": "Covered for BMI 35 or higher with comorbidity",
            "service_description": "Laparoscopic bariatric bypass",
            "modifier_rules": None,
            "source": {"doc_id": "d1", "excerpt_hash": "a" * 64, "char_offset_start": 0, "char_offset_end": 50},
        }
    }
    base_metrics = score_predictions_against_gold(gold, pred_good)
    assert base_metrics["codes"]["cpt_hcpcs"]["f1"] == 1.0
    assert base_metrics["categorical"]["coverage_decision"]["exact_match_accuracy"] == 1.0
    assert base_metrics["citation_integrity"]["resolvability_pass_rate"] == 1.0

    pred_bad = {
        "P1": {**pred_good["P1"], "prior_auth_required": False, "cpt_hcpcs_codes": ["43644"]}
    }
    cur_metrics = score_predictions_against_gold(gold, pred_bad)
    ok, failures = check_regression_gate(cur_metrics, base_metrics, max_drop=0.05)
    assert ok is False
    assert any("prior_auth_required.f1" in f for f in failures)


def test_citation_resolvability_and_review_queue(tmp_path: Path) -> None:
    sf = get_session_factory(f"sqlite:///{(tmp_path / 'val.db').as_posix()}")
    text = "Coverage Criteria\nPrior auth required for 43644."
    h = sha256_text(text)
    with sf() as session:
        session.add(
            ParsedChunkORM(
                chunk_id="c1",
                doc_id="d1",
                section_heading="Coverage Criteria",
                page_number=1,
                char_offset_start=0,
                char_offset_end=len(text),
                excerpt_hash=h,
                char_length=len(text),
                chunk_text=text,
            )
        )
        rec = ExtractedRecordORM(
            record_id="r1",
            payer="UHC",
            policy_id="UHC-1",
            policy_title="Test",
            policy_topic="bariatric_surgery",
            version_hash=h,
            service_description="desc",
            cpt_hcpcs_codes=["43644"],
            icd10_diagnosis_codes=["E66.01"],
            coverage_decision="covered_with_criteria",
            clinical_criteria_summary="summary",
            prior_auth_required=True,
            source_json={
                "doc_id": "d1",
                "section_heading": "Coverage Criteria",
                "page_number": 1,
                "char_offset_start": 0,
                "char_offset_end": len(text),
                "excerpt_hash": h,
            },
            extraction_confidence=0.62,
            hallucination_check_passed=False,
            needs_human_review=True,
            review_status="pending",
        )
        session.add(rec)
        session.commit()

        assert check_citation_resolvable(session, rec) is True
        assert len(list_review_queue(session)) == 1
        updated = submit_review_decision(
            session, "r1", action="approve", reviewer="qa_analyst", notes="Verified against source."
        )
        assert updated.review_status == "approved"
        assert updated.needs_human_review is False
        assert updated.reviewed_by == "qa_analyst"
