"""One-command backend, database, compliance, and accuracy audit script.

Usage:
  python -m scripts.audit_snapshot
  python -m scripts.audit_snapshot --json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from sqlalchemy import func, text

from common.config import get_settings
from common.db import (
    CanonicalServiceORM,
    ExtractedRecordORM,
    LLMCacheORM,
    LLMUsageLedgerORM,
    ParsedChunkORM,
    RawDocumentORM,
    RefCMSPolicyORM,
    RefHCPCSCodeORM,
    RefICD10CMORM,
    RefNCCIEditORM,
    ValidationRunORM,
    VariationFindingORM,
    get_session_factory,
)
from validation.scorer import check_citation_resolvable


def check_env_readiness() -> dict[str, str]:
    env_path = Path(".env")
    if not env_path.exists():
        return {"_file": "MISSING (.env not found)"}
    status: dict[str, str] = {}
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip()
        if not v:
            status[k] = "EMPTY"
        elif any(tok in v.lower() for tok in ("your_", "changeme", "example.org")):
            status[k] = "PLACEHOLDER"
        else:
            status[k] = "CONFIGURED"
    return status


def build_audit_report() -> dict[str, Any]:
    settings = get_settings()
    sf = get_session_factory(settings.database_url)
    with sf() as s:
        table_counts = {
            "raw_documents": s.query(RawDocumentORM).count(),
            "raw_documents_current": s.query(RawDocumentORM).filter_by(is_current=True).count(),
            "parsed_chunks": s.query(ParsedChunkORM).count(),
            "extracted_records": s.query(ExtractedRecordORM).count(),
            "extracted_approved": s.query(ExtractedRecordORM).filter_by(review_status="approved").count(),
            "extracted_pending": s.query(ExtractedRecordORM).filter_by(review_status="pending").count(),
            "extracted_quarantined": s.query(ExtractedRecordORM).filter_by(review_status="quarantined").count(),
            "llm_cache": s.query(LLMCacheORM).count(),
            "llm_usage_ledger": s.query(LLMUsageLedgerORM).count(),
            "ref_icd10cm": s.query(RefICD10CMORM).count(),
            "ref_cms_ncd": s.query(RefCMSPolicyORM).filter_by(document_type="NCD").count(),
            "ref_cms_lcd": s.query(RefCMSPolicyORM).filter_by(document_type="LCD").count(),
            "ref_hcpcs": s.query(RefHCPCSCodeORM).count(),
            "ref_ncci_edits": s.query(RefNCCIEditORM).count(),
            "canonical_services": s.query(CanonicalServiceORM).count(),
            "variation_findings": s.query(VariationFindingORM).count(),
            "validation_runs": s.query(ValidationRunORM).count(),
        }

        lineage = dict(
            s.query(RawDocumentORM.source_type, func.count(RawDocumentORM.doc_id))
            .filter_by(is_current=True)
            .group_by(RawDocumentORM.source_type)
            .all()
        )

        by_payer = dict(
            s.query(ExtractedRecordORM.payer, func.count(ExtractedRecordORM.record_id))
            .filter(ExtractedRecordORM.superseded_by.is_(None))
            .group_by(ExtractedRecordORM.payer)
            .all()
        )

        all_recs = s.query(ExtractedRecordORM).filter(ExtractedRecordORM.superseded_by.is_(None)).all()
        cit_ok = sum(1 for r in all_recs if check_citation_resolvable(s, r))
        cit_bad = [r.policy_id for r in all_recs if not check_citation_resolvable(s, r)]

        review_queue = [
            {
                "payer": r.payer,
                "policy_id": r.policy_id,
                "status": r.review_status,
                "confidence": r.extraction_confidence,
                "reason": r.quarantine_reason,
            }
            for r in s.query(ExtractedRecordORM)
            .filter(ExtractedRecordORM.review_status.in_(["pending", "quarantined"]))
            .all()
        ]

        top_findings = [
            {
                "severity": f.severity_score,
                "risk_points": f.weighted_risk_points,
                "type": f.comparison_type,
                "service": f.canonical_service_key,
                "pair": f"{f.payer_a} vs {f.payer_b}",
                "mismatched": f.mismatched_fields,
                "signal": f.payment_integrity_signal,
            }
            for f in s.query(VariationFindingORM)
            .order_by(VariationFindingORM.severity_score.desc(), VariationFindingORM.weighted_risk_points.desc())
            .limit(10)
            .all()
        ]

        tok_in, tok_out, cost_usd = (
            s.query(
                func.coalesce(func.sum(LLMUsageLedgerORM.input_tokens), 0),
                func.coalesce(func.sum(LLMUsageLedgerORM.output_tokens), 0),
                func.coalesce(func.sum(LLMUsageLedgerORM.estimated_cost_usd), 0.0),
            )
            .filter(LLMUsageLedgerORM.cache_hit.is_(False))
            .one()
        )
        cache_hits = s.query(LLMUsageLedgerORM).filter_by(cache_hit=True).count()
        latest_val = s.query(ValidationRunORM).order_by(ValidationRunORM.created_at.desc()).first()

        return {
            "database_url": settings.database_url.split("://")[0] + "://...",
            "env_readiness": check_env_readiness(),
            "table_counts": table_counts,
            "source_lineage": lineage,
            "records_by_payer": by_payer,
            "citation_integrity": {"verified": cit_ok, "total": len(all_recs), "failed_ids": cit_bad},
            "review_queue": review_queue,
            "top_variations": top_findings,
            "llm_cost": {
                "input_tokens": int(tok_in),
                "output_tokens": int(tok_out),
                "estimated_cost_usd": round(float(cost_usd), 5),
                "cache_hits": cache_hits,
                "budget_tokens": settings.llm_monthly_token_budget,
            },
            "latest_validation": (
                {
                    "run_id": latest_val.run_id,
                    "passed_gate": latest_val.passed_gate,
                    "model_name": latest_val.model_name,
                    "metrics": latest_val.metrics_json,
                }
                if latest_val
                else None
            ),
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="Audit PolicyPulse database, lineage, citations, and costs.")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON output.")
    args = parser.parse_args()
    report = build_audit_report()

    if args.json:
        print(json.dumps(report, indent=2))
        return

    print("=== 1. .ENV READINESS (values masked) ===")
    for k, v in report["env_readiness"].items():
        if v != "CONFIGURED":
            print(f"  [WARN] {k}: {v}")
    configured_n = sum(1 for v in report["env_readiness"].values() if v == "CONFIGURED")
    print(f"  Configured keys: {configured_n}/{len(report['env_readiness'])}")

    print("\n=== 2. TABLE ROW COUNTS ===")
    for k, v in report["table_counts"].items():
        print(f"  {k:24s}: {v:,}")

    print("\n=== 3. DATA LINEAGE (live vs benchmark fixtures) ===")
    for k, v in report["source_lineage"].items():
        print(f"  {k:24s}: {v}")

    print("\n=== 4. CITATION HASH INTEGRITY ===")
    ci = report["citation_integrity"]
    print(f"  Verified: {ci['verified']} / {ci['total']} | Failed: {ci['failed_ids']}")

    print("\n=== 5. HUMAN REVIEW QUEUE ===")
    if not report["review_queue"]:
        print("  (empty)")
    for item in report["review_queue"]:
        print(f"  [{item['status'].upper()}] {item['payer']} {item['policy_id']} (conf={item['confidence']}): {item['reason']}")

    print("\n=== 6. LLM TOKEN & COST LEDGER ===")
    lc = report["llm_cost"]
    print(
        f"  Input: {lc['input_tokens']:,} | Output: {lc['output_tokens']:,} | "
        f"Est. USD: ${lc['estimated_cost_usd']:.5f} | Cache hits: {lc['cache_hits']} | "
        f"Budget: {lc['budget_tokens']:,} tokens"
    )

    print("\n=== 7. TOP VARIATION FINDINGS ===")
    for f in report["top_variations"][:8]:
        print(f"  [{f['severity']}/5 | {f['risk_points']:5.2f}pts] {f['service']} | {f['pair']} ({f['type']})")
        print(f"      {f['signal']}")

    print("\n=== 8. LATEST GOLD-SET VALIDATION ===")
    lv = report["latest_validation"]
    if lv:
        m = lv["metrics"]
        print(f"  Run: {lv['run_id']} | Model: {lv['model_name']} | Passed: {lv['passed_gate']}")
        print(
            f"  CPT F1={m['codes']['cpt_hcpcs']['f1']} | ICD10 F1={m['codes']['icd10_cm']['f1']} | "
            f"Cov Acc={m['categorical']['coverage_decision']['exact_match_accuracy']} | "
            f"PA Acc={m['categorical']['prior_auth_required']['exact_match_accuracy']} | "
            f"ROUGE-L={m['free_text']['clinical_criteria_summary']['rouge_l_f1']} | "
            f"Citations={m['citation_integrity']['resolvability_pass_rate']}"
        )


if __name__ == "__main__":
    main()
