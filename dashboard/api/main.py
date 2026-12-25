"""FastAPI backend serving normalized policy records, variation findings, gold-set metrics, and review queue."""

from __future__ import annotations

from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from common.config import get_settings
from common.db import (
    CanonicalServiceORM,
    ExtractedRecordORM,
    LLMUsageLedgerORM,
    ParsedChunkORM,
    RawDocumentORM,
    RefCMSPolicyORM,
    RefICD10CMORM,
    RefNCCIEditORM,
    ValidationRunORM,
    VariationFindingORM,
    get_session_factory,
)
from validation.review_queue import list_review_queue, submit_review_decision
from validation.scorer import check_citation_resolvable
from variation_engine.engine import run_variation_engine

app = FastAPI(
    title="Payer Policy Benchmarking API",
    version="0.1.0",
    description="Auditable cross-payer and payer-vs-Medicare policy benchmarking API.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

_settings = get_settings()
_SessionFactory = get_session_factory(_settings.database_url)


def get_db():
    session = _SessionFactory()
    try:
        yield session
    finally:
        session.close()


class ReviewSubmission(BaseModel):
    action: str  # approve | reject
    reviewer: str
    override_coverage_decision: str | None = None
    override_prior_auth: bool | None = None
    notes: str | None = None


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "version": "0.1.0"}


@app.get("/api/overview")
def overview(db: Session = Depends(get_db)) -> dict[str, Any]:
    total_docs = db.query(RawDocumentORM).filter_by(is_current=True).count()
    live_cms_docs = db.query(RawDocumentORM).filter_by(is_current=True, source_type="live_cms_api").count()
    live_payer_docs = db.query(RawDocumentORM).filter_by(is_current=True, source_type="live_payer_web").count()
    benchmark_docs = db.query(RawDocumentORM).filter_by(is_current=True, source_type="benchmark_fixture").count()
    total_records = db.query(ExtractedRecordORM).filter(ExtractedRecordORM.superseded_by.is_(None)).count()
    approved_records = (
        db.query(ExtractedRecordORM)
        .filter(ExtractedRecordORM.superseded_by.is_(None), ExtractedRecordORM.review_status == "approved")
        .count()
    )
    pending_review = (
        db.query(ExtractedRecordORM)
        .filter(ExtractedRecordORM.review_status.in_(["pending", "quarantined"]))
        .count()
    )
    high_severity = db.query(VariationFindingORM).filter(VariationFindingORM.severity_score >= 4).count()
    total_findings = db.query(VariationFindingORM).count()
    icd10_count = db.query(RefICD10CMORM).count()
    cms_ncd_count = db.query(RefCMSPolicyORM).filter_by(document_type="NCD").count()
    cms_lcd_count = db.query(RefCMSPolicyORM).filter_by(document_type="LCD").count()
    ncci_count = db.query(RefNCCIEditORM).count()

    avg_conf = (
        db.query(func.avg(ExtractedRecordORM.extraction_confidence))
        .filter(ExtractedRecordORM.superseded_by.is_(None))
        .scalar()
    )
    token_totals = db.query(
        func.coalesce(func.sum(LLMUsageLedgerORM.input_tokens), 0),
        func.coalesce(func.sum(LLMUsageLedgerORM.output_tokens), 0),
        func.coalesce(func.sum(LLMUsageLedgerORM.estimated_cost_usd), 0.0),
    ).filter(LLMUsageLedgerORM.cache_hit.is_(False)).one()
    cache_hits = db.query(LLMUsageLedgerORM).filter(LLMUsageLedgerORM.cache_hit.is_(True)).count()

    latest_val = db.query(ValidationRunORM).order_by(ValidationRunORM.created_at.desc()).first()

    return {
        "documents": {
            "current": total_docs,
            "live_cms_api": live_cms_docs,
            "live_payer_web": live_payer_docs,
            "benchmark_fixture": benchmark_docs,
        },
        "records": {
            "total_current": total_records,
            "approved": approved_records,
            "pending_or_quarantined": pending_review,
            "avg_confidence": round(float(avg_conf or 0.0), 4),
        },
        "variations": {"total": total_findings, "high_or_critical": high_severity},
        "reference_data": {
            "icd10_cm_fy2026": icd10_count,
            "cms_ncds": cms_ncd_count,
            "cms_lcds": cms_lcd_count,
            "ncci_edits": ncci_count,
        },
        "llm_cost": {
            "input_tokens": int(token_totals[0]),
            "output_tokens": int(token_totals[1]),
            "estimated_cost_usd": round(float(token_totals[2]), 5),
            "cache_hits": cache_hits,
            "monthly_budget_tokens": _settings.llm_monthly_token_budget,
        },
        "latest_validation": (
            {
                "run_id": latest_val.run_id,
                "model_name": latest_val.model_name,
                "prompt_version": latest_val.prompt_version,
                "passed_gate": latest_val.passed_gate,
                "metrics": latest_val.metrics_json,
            }
            if latest_val
            else None
        ),
    }


@app.get("/api/policies")
def list_policies(
    payer: str | None = None,
    topic: str | None = None,
    coverage_decision: str | None = None,
    include_superseded: bool = False,
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    q = db.query(ExtractedRecordORM)
    if not include_superseded:
        q = q.filter(ExtractedRecordORM.superseded_by.is_(None))
    if payer:
        q = q.filter(ExtractedRecordORM.payer == payer.upper())
    if topic:
        q = q.filter(ExtractedRecordORM.policy_topic == topic)
    if coverage_decision:
        q = q.filter(ExtractedRecordORM.coverage_decision == coverage_decision)
    rows = q.order_by(ExtractedRecordORM.policy_topic.asc(), ExtractedRecordORM.payer.asc()).all()
    out: list[dict[str, Any]] = []
    for r in rows:
        item = r.to_schema_dict()
        item["review_status"] = r.review_status
        item["canonical_service_key"] = r.canonical_service_key
        item["extraction_model"] = r.extraction_model
        item["extraction_mode"] = r.extraction_mode
        item["quarantine_reason"] = r.quarantine_reason
        source_doc = db.get(RawDocumentORM, (r.source_json or {}).get("doc_id", ""))
        item["source_type"] = source_doc.source_type if source_doc else None
        item["source_url"] = source_doc.source_url if source_doc else None
        item["is_real_live_source"] = (
            bool((source_doc.metadata_json or {}).get("is_real_live_source"))
            if source_doc
            else False
        )
        out.append(item)
    return out


@app.get("/api/policies/{record_id}/source")
def get_policy_source(record_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    rec = db.get(ExtractedRecordORM, record_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="Record not found")
    src = rec.source_json or {}
    doc = db.get(RawDocumentORM, src.get("doc_id", ""))
    chunk = (
        db.query(ParsedChunkORM)
        .filter_by(doc_id=src.get("doc_id", ""), excerpt_hash=src.get("excerpt_hash", ""))
        .first()
    )
    resolvable = check_citation_resolvable(db, rec)
    return {
        "record_id": rec.record_id,
        "citation": src,
        "resolvable": resolvable,
        "source_type": doc.source_type if doc else None,
        "source_url": doc.source_url if doc else None,
        "is_real_live_source": bool((doc.metadata_json or {}).get("is_real_live_source")) if doc else False,
        "excerpt_preview": (
            chunk.chunk_text if chunk and not chunk.is_licensed_restricted else "[Redacted — licensed text]"
        ),
    }


@app.get("/api/services")
def list_canonical_services(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    rows = db.query(CanonicalServiceORM).order_by(CanonicalServiceORM.topic.asc()).all()
    return [
        {
            "canonical_service_key": r.canonical_service_key,
            "display_name": r.display_name,
            "topic": r.topic,
            "cpt_hcpcs_codes": r.cpt_hcpcs_codes,
            "medicare_ncd_lcd_id": r.medicare_ncd_lcd_id,
            "medicare_coverage_decision": r.medicare_coverage_decision,
            "medicare_prior_auth_required": r.medicare_prior_auth_required,
            "medicare_frequency_limits": r.medicare_frequency_limits,
            "medicare_icd10_codes": r.medicare_icd10_codes,
            "medicare_coverage_summary": r.medicare_coverage_summary,
        }
        for r in rows
    ]


@app.get("/api/variations")
def list_variations(
    comparison_type: str | None = Query(default=None),
    canonical_service_key: str | None = Query(default=None),
    payer: str | None = Query(default=None),
    min_severity: int = Query(default=1, ge=1, le=5),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    q = db.query(VariationFindingORM).filter(VariationFindingORM.severity_score >= min_severity)
    if comparison_type:
        q = q.filter(VariationFindingORM.comparison_type == comparison_type)
    if canonical_service_key:
        q = q.filter(VariationFindingORM.canonical_service_key == canonical_service_key)
    if payer:
        pu = payer.upper()
        q = q.filter((VariationFindingORM.payer_a == pu) | (VariationFindingORM.payer_b == pu))
    rows = q.order_by(VariationFindingORM.severity_score.desc(), VariationFindingORM.weighted_risk_points.desc()).all()
    return [
        {
            "finding_id": r.finding_id,
            "canonical_service_key": r.canonical_service_key,
            "topic": r.topic,
            "comparison_type": r.comparison_type,
            "payer_a": r.payer_a,
            "payer_b": r.payer_b,
            "record_a_id": r.record_a_id,
            "record_b_id": r.record_b_id,
            "severity_score": r.severity_score,
            "weighted_risk_points": r.weighted_risk_points,
            "mismatched_fields": r.mismatched_fields,
            "field_diffs": r.field_diffs,
            "payment_integrity_signal": r.payment_integrity_signal,
        }
        for r in rows
    ]


@app.get("/api/review-queue")
def get_review_queue(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    rows = list_review_queue(db, include_quarantined=True)
    return [
        {
            **r.to_schema_dict(),
            "review_status": r.review_status,
            "quarantine_reason": r.quarantine_reason,
            "extraction_model": r.extraction_model,
        }
        for r in rows
    ]


@app.post("/api/review-queue/{record_id}")
def resolve_review_item(
    record_id: str,
    body: ReviewSubmission,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    try:
        updated = submit_review_decision(
            db,
            record_id,
            action=body.action,
            reviewer=body.reviewer,
            override_coverage_decision=body.override_coverage_decision,
            override_prior_auth=body.override_prior_auth,
            notes=body.notes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # Recompute variation scores after human review approval
    stats = run_variation_engine(db, include_unreviewed=False)
    return {"record_id": updated.record_id, "review_status": updated.review_status, "variation_refresh": stats}


@app.get("/api/validation-runs")
def list_validation_runs(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    rows = db.query(ValidationRunORM).order_by(ValidationRunORM.created_at.desc()).limit(20).all()
    return [
        {
            "run_id": r.run_id,
            "model_name": r.model_name,
            "prompt_version": r.prompt_version,
            "gold_set_version": r.gold_set_version,
            "record_count": r.record_count,
            "passed_gate": r.passed_gate,
            "metrics": r.metrics_json,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]
