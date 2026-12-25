"""Integration test running a 3-document frozen snapshot end-to-end through all 6 stages."""

from __future__ import annotations

from pathlib import Path

from common.config import Settings
from common.db import RawDocumentORM, VariationFindingORM, get_session_factory
from extraction.extractor import extract_policy_document
from extraction.llm_client import GeminiFlashClient, HallucinationCheckPayload, LLMExtractionPayload
from ingestion.storage import LocalObjectStore, persist_raw_document
from normalization.reference_data.load_hcpcs import load_hcpcs_reference
from normalization.service_mapper import run_normalization
from parsing.chunker import parse_and_store_document
from validation.scorer import check_citation_resolvable
from variation_engine.engine import run_variation_engine


class DeterministicStubClient(GeminiFlashClient):
    def _invoke_gemini(self, *, model_name: str, prompt: str, response_schema: type):
        if response_schema is LLMExtractionPayload:
            if "NOT required" in prompt:
                pa, cov, icds = False, "covered_with_criteria", ["E66.01", "Z68.41"]
            elif "not_covered" in prompt or "Not covered" in prompt:
                pa, cov, icds = True, "not_covered", ["E66.01"]
            else:
                pa, cov, icds = True, "covered_with_criteria", ["E66.01", "Z68.41", "Z68.35"]
            return (
                LLMExtractionPayload(
                    service_description="Laparoscopic bariatric surgery.",
                    effective_date="2026-01-01",
                    cpt_hcpcs_codes=["43644", "43775"],
                    icd10_diagnosis_codes=icds,
                    coverage_decision=cov,
                    clinical_criteria_summary="BMI threshold criteria apply.",
                    prior_auth_required=pa,
                    frequency_limits="One per lifetime.",
                    model_confidence=0.95,
                ),
                300,
                100,
            )
        return (HallucinationCheckPayload(passed=True, contradictions=[], reasoning="Consistent."), 150, 40)


def test_full_pipeline_three_doc_snapshot(tmp_path: Path) -> None:
    db_url = f"sqlite:///{(tmp_path / 'e2e.db').as_posix()}"
    cfg = Settings(database_url=db_url, raw_store_dir=tmp_path / "raw", llm_cache_enabled=True)
    sf = get_session_factory(db_url)
    store = LocalObjectStore(tmp_path / "raw")
    client = DeterministicStubClient(cfg)

    docs_spec = [
        ("CMS_MEDICARE", "NCD_100.1", "<html><body><h2>Indications</h2><p>43644 43775 E66.01 Z68.41 PA NOT required.</p></body></html>"),
        ("UHC", "UHC-BAR-001", "<html><body><h2>Criteria</h2><p>43644 43775 E66.01 Z68.41 Z68.35 PA required.</p></body></html>"),
        ("HUMANA", "HUM-BAR-002", "<html><body><h2>Criteria</h2><p>43644 43775 E66.01 Not covered.</p></body></html>"),
    ]

    with sf() as session:
        load_hcpcs_reference(session)
        for payer, pid, html in docs_spec:
            res = persist_raw_document(
                session, store, payer=payer, policy_id=pid, policy_title="Bariatric",
                policy_topic="bariatric_surgery", source_url=f"https://example.org/{pid}",
                source_type="benchmark_fixture", doc_format="html", raw_bytes=html.encode(), effective_date="2026-01-01",
            )
            doc = session.get(RawDocumentORM, res.doc_id)
            chunks = parse_and_store_document(session, store, doc)
            rec = extract_policy_document(session, doc, chunks, llm_client=client, settings=cfg)
            assert check_citation_resolvable(session, rec) is True

        norm = run_normalization(session)
        assert norm["records_mapped"] == 3

        var = run_variation_engine(session, include_unreviewed=False)
        assert var["payer_vs_medicare"] == 2
        assert var["payer_vs_payer"] == 1
        findings = session.query(VariationFindingORM).all()
        assert any(f.severity_score >= 4 for f in findings)
