"""Diverse edge-case tests verifying correctness, trust guardrails, and extensibility."""

from __future__ import annotations

from pathlib import Path

import yaml

from common.db import ExtractedRecordORM, ParsedChunkORM, VariationFindingORM, get_session_factory
from common.hashing import sha256_text
from ingestion.crawlers.registry import get_crawler
from normalization.service_mapper import resolve_canonical_service_key, run_normalization
from validation.review_queue import submit_review_decision
from validation.scorer import check_citation_resolvable
from variation_engine.diff_rules import diff_categorical, diff_set, diff_text
from variation_engine.engine import compare_policy_dicts, run_variation_engine


def test_citation_tamper_detected(tmp_path: Path) -> None:
    sf = get_session_factory(f"sqlite:///{(tmp_path / 'tamper.db').as_posix()}")
    original = "Coverage Criteria\nCPT 43644 covered when BMI >= 35."
    h = sha256_text(original)
    with sf() as session:
        chunk = ParsedChunkORM(
            chunk_id="c1",
            doc_id="d1",
            section_heading="Coverage Criteria",
            page_number=1,
            char_offset_start=0,
            char_offset_end=len(original),
            excerpt_hash=h,
            char_length=len(original),
            chunk_text=original,
        )
        rec = ExtractedRecordORM(
            record_id="r1",
            payer="UHC",
            policy_id="UHC-T1",
            policy_title="Test",
            policy_topic="bariatric_surgery",
            version_hash=h,
            service_description="desc",
            cpt_hcpcs_codes=["43644"],
            icd10_diagnosis_codes=["E66.01"],
            coverage_decision="covered_with_criteria",
            clinical_criteria_summary="summary",
            prior_auth_required=False,
            source_json={
                "doc_id": "d1",
                "section_heading": "Coverage Criteria",
                "page_number": 1,
                "char_offset_start": 0,
                "char_offset_end": len(original),
                "excerpt_hash": h,
            },
            extraction_confidence=0.95,
            hallucination_check_passed=True,
            needs_human_review=False,
            review_status="approved",
        )
        session.add_all([chunk, rec])
        session.commit()
        assert check_citation_resolvable(session, rec) is True

        # Tamper with stored chunk text -> hash check must fail!
        chunk.chunk_text = "Coverage Criteria\nCPT 43644 NOT covered."
        session.commit()
        assert check_citation_resolvable(session, rec) is False


def test_review_override_recomputes_variation_score(tmp_path: Path) -> None:
    sf = get_session_factory(f"sqlite:///{(tmp_path / 'rev.db').as_posix()}")
    h = sha256_text("doc")
    src = {
        "doc_id": "d1", "section_heading": "S", "page_number": 1,
        "char_offset_start": 0, "char_offset_end": 3, "excerpt_hash": h,
    }
    with sf() as session:
        session.add(
            ExtractedRecordORM(
                record_id="r_hum",
                payer="HUMANA",
                policy_id="HUM-ACU-006",
                policy_title="Acupuncture",
                policy_topic="acupuncture_clbp",
                version_hash=h,
                service_description="Acupuncture for cLBP",
                cpt_hcpcs_codes=["97810", "97813"],
                icd10_diagnosis_codes=["M54.50", "M54.59"],
                coverage_decision="covered_with_criteria",
                clinical_criteria_summary="12 visits in 90 days, PA after visit 8.",
                prior_auth_required=True,
                frequency_limits="Up to 12 visits in 90 days; max 20/year.",
                source_json=src,
                extraction_confidence=0.80,
                hallucination_check_passed=False,
                needs_human_review=True,
                review_status="pending",
            )
        )
        session.commit()
        run_normalization(session)
        # Pending record excluded initially
        assert run_variation_engine(session, include_unreviewed=False)["total_findings"] == 0

        # Reviewer approves with override prior_auth_required=False
        submit_review_decision(
            session, "r_hum", action="approve", reviewer="lead_auditor",
            override_prior_auth=False, notes="Conditional after visit 8, not blanket PA.",
        )
        stats = run_variation_engine(session, include_unreviewed=False)
        assert stats["payer_vs_medicare"] == 1
        finding = session.query(VariationFindingORM).one()
        assert "prior_auth_required" not in finding.mismatched_fields


def test_variation_edge_cases_empty_and_disjoint_sets() -> None:
    assert diff_set([], [])["jaccard_overlap"] == 1.0
    assert diff_set([], [])["mismatch"] is False
    assert diff_set(["A01.0"], ["B02.0"])["jaccard_overlap"] == 0.0
    assert diff_set(["A01.0"], ["B02.0"])["mismatch"] is True
    assert diff_categorical("covered", None)["comparable"] is False
    assert diff_text("Limit 12 visits", None)["mismatch"] is True

    # Identical policies with missing modifier rules score severity 1
    res = compare_policy_dicts(
        {"coverage_decision": "covered", "prior_auth_required": False, "icd10_diagnosis_codes": ["Z12.31"]},
        {"coverage_decision": "covered", "prior_auth_required": False, "icd10_diagnosis_codes": ["Z12.31"]},
    )
    assert res["severity_score"] == 1


def test_topic_fallback_and_unmapped_key() -> None:
    assert resolve_canonical_service_key([], "bariatric_surgery") == "BARIATRIC_SURGERY_PRIMARY"
    assert resolve_canonical_service_key(["99999"], "brand_new_topic") == "UNMAPPED_BRAND_NEW_TOPIC"


def test_dynamic_sixth_payer_onboarding(tmp_path: Path, monkeypatch) -> None:
    cfg_file = tmp_path / "allowed_sources.yaml"
    cfg_file.write_text(
        yaml.safe_dump({
            "defaults": {"respect_robots_txt": True, "user_agent": "TestBot/1.0"},
            "sources": {
                "KAISER": {
                    "display_name": "Kaiser",
                    "mode": "benchmark_fixture",
                    "base_url": "https://example.org",
                    "allowed_paths": ["/policies/"],
                    "delay_seconds": 1.0,
                }
            },
        }),
        encoding="utf-8",
    )
    crawler = get_crawler("KAISER", allowlist_path=cfg_file)
    assert crawler.payer_code == "KAISER"
