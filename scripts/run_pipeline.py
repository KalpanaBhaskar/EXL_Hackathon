"""End-to-end idempotent runner for the 6-stage Payer Policy Benchmarking Pipeline.

Stages:
  1. Reference Data (FY2026 ICD-10-CM, CMS NCD/LCD, HCPCS/CPT-number-only, NCCI PTP)
  2. Ingestion & Versioning (live CMS API + 5 commercial payer crawlers)
  3. Layout-Aware Parsing & Section Chunking
  4. Gemini Flash Extraction + Hallucination Verification Gate (with hash cache & budget breaker)
  5. Normalization to Canonical Services & Medicare Baseline
  6. Deterministic Variation Engine + Gold-Set Evaluation
"""

from __future__ import annotations

import argparse
import json
from typing import Sequence

from common.config import get_settings
from common.db import ExtractedRecordORM, RawDocumentORM, RefICD10CMORM, get_session_factory
from common.logging_utils import get_logger
from extraction.extractor import extract_policy_document
from extraction.llm_client import GeminiFlashClient
from ingestion.crawlers.registry import get_crawler
from ingestion.storage import LocalObjectStore
from normalization.reference_data.load_hcpcs import load_hcpcs_reference
from normalization.reference_data.load_icd10 import run_load_icd10
from normalization.reference_data.load_ncci import load_ncci_edits
from normalization.reference_data.load_ncd_lcd import run_load_cms_catalog
from normalization.service_mapper import run_normalization
from parsing.chunker import parse_and_store_document
from validation.scorer import evaluate_db_against_gold_set
from variation_engine.engine import run_variation_engine

logger = get_logger(__name__)

ALL_PAYERS = ["CMS_MEDICARE", "UHC", "AETNA", "CIGNA", "ANTHEM", "HUMANA"]


def run_pipeline(
    *,
    payers: Sequence[str] = ALL_PAYERS,
    topics: list[str] | None = None,
    skip_refs: bool = False,
    skip_live_cms: bool = False,
    skip_hallucination_gate: bool = False,
    force_extract: bool = False,
    max_extract_docs: int | None = None,
) -> dict:
    settings = get_settings()
    sf = get_session_factory(settings.database_url)
    store = LocalObjectStore(settings.raw_store_dir)
    llm_client = GeminiFlashClient(settings)

    summary: dict = {"ingestion": {}, "parsing": 0, "extraction": {}, "normalization": {}, "variation": {}, "validation": {}}

    with sf() as session:
        # 1. Reference tables
        if not skip_refs:
            if session.query(RefICD10CMORM).count() == 0:
                run_load_icd10()
            load_hcpcs_reference(session)
            load_ncci_edits(session)
            if not skip_live_cms:
                run_load_cms_catalog(include_lcds=True)

        # 2. Ingestion
        for payer in payers:
            if payer == "CMS_MEDICARE" and skip_live_cms:
                continue
            crawler = get_crawler(payer)
            res = crawler.crawl(session, topics=topics)
            summary["ingestion"][payer] = {
                "total": len(res),
                "new": sum(1 for r in res if not r.skipped_unchanged),
                "skipped_unchanged": sum(1 for r in res if r.skipped_unchanged),
            }

        # 3. Parsing & Chunking (current docs)
        current_docs = session.query(RawDocumentORM).filter_by(is_current=True).all()
        if topics:
            tset = set(topics)
            current_docs = [d for d in current_docs if d.policy_topic in tset]
        if payers:
            pset = {p.upper() for p in payers}
            current_docs = [d for d in current_docs if d.payer in pset]

        chunks_by_doc: dict[str, list] = {}
        for doc in current_docs:
            chunks = parse_and_store_document(session, store, doc)
            chunks_by_doc[doc.doc_id] = chunks
            summary["parsing"] += len(chunks)

        # 4. Extraction (Gemini Flash + Hallucination Gate)
        target_docs = current_docs[:max_extract_docs] if max_extract_docs is not None else current_docs
        extracted = 0
        flagged = 0
        cache_hits = 0
        for doc in target_docs:
            rec = extract_policy_document(
                session,
                doc,
                chunks_by_doc[doc.doc_id],
                llm_client=llm_client,
                settings=settings,
                run_hallucination_gate=not skip_hallucination_gate,
                force=force_extract,
            )
            extracted += 1
            if rec.needs_human_review:
                flagged += 1
            if rec.extraction_mode == "cache":
                cache_hits += 1
        summary["extraction"] = {"processed": extracted, "flagged_for_review": flagged, "cache_hits": cache_hits}

        # 5. Normalization
        summary["normalization"] = run_normalization(session)

        # 6. Variation Engine
        summary["variation"] = run_variation_engine(session, include_unreviewed=False)

        # 7. Gold-set validation (if gold policies are extracted)
        has_extracted = session.query(ExtractedRecordORM).count() > 0
        if has_extracted:
            val = evaluate_db_against_gold_set(
                session,
                model_name=settings.gemini_extraction_model,
                prompt_version="v1.0",
                persist=True,
            )
            summary["validation"] = {
                "passed_gate": val["passed_gate"],
                "evaluated_records": val["metrics"]["evaluated_records"],
                "cpt_f1": val["metrics"]["codes"]["cpt_hcpcs"]["f1"],
                "icd10_f1": val["metrics"]["codes"]["icd10_cm"]["f1"],
                "coverage_acc": val["metrics"]["categorical"]["coverage_decision"]["exact_match_accuracy"],
                "pa_acc": val["metrics"]["categorical"]["prior_auth_required"]["exact_match_accuracy"],
                "criteria_rouge_l": val["metrics"]["free_text"]["clinical_criteria_summary"]["rouge_l_f1"],
                "citation_pass_rate": val["metrics"]["citation_integrity"]["resolvability_pass_rate"],
            }

    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Payer Policy Benchmarking Pipeline end-to-end.")
    parser.add_argument("--payers", nargs="+", default=ALL_PAYERS)
    parser.add_argument("--topics", nargs="+", default=None)
    parser.add_argument("--skip-refs", action="store_true")
    parser.add_argument("--skip-live-cms", action="store_true")
    parser.add_argument("--skip-hallucination-gate", action="store_true")
    parser.add_argument("--force-extract", action="store_true")
    parser.add_argument("--max-extract-docs", type=int, default=None)
    args = parser.parse_args()

    result = run_pipeline(
        payers=args.payers,
        topics=args.topics,
        skip_refs=args.skip_refs,
        skip_live_cms=args.skip_live_cms,
        skip_hallucination_gate=args.skip_hallucination_gate,
        force_extract=args.force_extract,
        max_extract_docs=args.max_extract_docs,
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
