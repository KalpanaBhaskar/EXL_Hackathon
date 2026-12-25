"""Variation engine orchestrating payer-vs-Medicare and payer-vs-payer comparisons."""

from __future__ import annotations

from collections import defaultdict
from itertools import combinations
from typing import Any

from sqlalchemy.orm import Session

from common.db import CanonicalServiceORM, ExtractedRecordORM, RawDocumentORM, VariationFindingORM
from common.logging_utils import get_logger
from variation_engine.diff_rules import diff_boolean, diff_categorical, diff_set, diff_text
from variation_engine.severity_scorer import build_payment_integrity_signal, compute_severity_score

logger = get_logger(__name__)


def _source_priority(session: Session, record: ExtractedRecordORM) -> tuple[int, float]:
    """Prefer a real live payer record, then the highest-confidence record."""
    source = record.source_json or {}
    doc = session.get(RawDocumentORM, source.get("doc_id", ""))
    live_priority = 1 if doc and doc.source_type == "live_payer_web" else 0
    return live_priority, float(record.extraction_confidence or 0.0)


def _deduplicate_commercial_records(
    session: Session,
    records: list[ExtractedRecordORM],
) -> list[ExtractedRecordORM]:
    """Return one canonical record per commercial payer, preferring live evidence."""
    by_payer: dict[str, ExtractedRecordORM] = {}
    for record in records:
        existing = by_payer.get(record.payer)
        if existing is None or _source_priority(session, record) > _source_priority(session, existing):
            by_payer[record.payer] = record
    return [by_payer[payer] for payer in sorted(by_payer)]


def compare_policy_dicts(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    field_diffs = {
        "coverage_decision": diff_categorical(a.get("coverage_decision"), b.get("coverage_decision")),
        "prior_auth_required": diff_boolean(a.get("prior_auth_required"), b.get("prior_auth_required")),
        "frequency_limits": diff_text(a.get("frequency_limits"), b.get("frequency_limits"), threshold=0.55),
        "icd10_diagnosis_codes": diff_set(a.get("icd10_diagnosis_codes"), b.get("icd10_diagnosis_codes"), threshold=0.80),
        "modifier_rules": diff_text(a.get("modifier_rules"), b.get("modifier_rules"), threshold=0.50),
        "clinical_criteria_summary": diff_text(a.get("clinical_criteria_summary"), b.get("clinical_criteria_summary"), threshold=0.60),
    }
    severity, points, mismatched = compute_severity_score(field_diffs)
    return {
        "severity_score": severity,
        "weighted_risk_points": points,
        "mismatched_fields": mismatched,
        "field_diffs": field_diffs,
    }


def run_variation_engine(session: Session, *, include_unreviewed: bool = False) -> dict[str, int]:
    """Compute all deterministic payer-vs-Medicare and payer-vs-payer variation findings.

    Section 10 rule 5: Records pending human review, rejected, or quarantined are excluded
    from variation scoring by default so untrusted extractions never skew insights.
    """
    session.query(VariationFindingORM).delete()
    session.commit()

    query = session.query(ExtractedRecordORM).filter(ExtractedRecordORM.superseded_by.is_(None))
    if not include_unreviewed:
        query = query.filter(ExtractedRecordORM.review_status == "approved")

    records = query.all()
    by_service: dict[str, list[ExtractedRecordORM]] = defaultdict(list)
    for rec in records:
        if rec.canonical_service_key and not rec.canonical_service_key.startswith("UNMAPPED_"):
            by_service[rec.canonical_service_key].append(rec)

    canon_map = {c.canonical_service_key: c for c in session.query(CanonicalServiceORM).all()}
    pvm_count = 0
    pvp_count = 0

    for svc_key, recs in sorted(by_service.items()):
        canon = canon_map.get(svc_key)
        commercial = [r for r in recs if r.payer != "CMS_MEDICARE"]
        commercial = _deduplicate_commercial_records(session, commercial)
        cms_rec = next((r for r in recs if r.payer == "CMS_MEDICARE"), None)

        # 1. Payer vs Medicare baseline
        if canon is not None:
            baseline = {
                "coverage_decision": cms_rec.coverage_decision if cms_rec else canon.medicare_coverage_decision,
                "prior_auth_required": cms_rec.prior_auth_required if cms_rec else canon.medicare_prior_auth_required,
                "frequency_limits": cms_rec.frequency_limits if cms_rec else canon.medicare_frequency_limits,
                "icd10_diagnosis_codes": (cms_rec.icd10_diagnosis_codes if cms_rec and cms_rec.icd10_diagnosis_codes else canon.medicare_icd10_codes),
                "modifier_rules": cms_rec.modifier_rules if cms_rec else canon.medicare_modifier_rules,
                "clinical_criteria_summary": cms_rec.clinical_criteria_summary if cms_rec else canon.medicare_coverage_summary,
            }
            for r in commercial:
                res = compare_policy_dicts(r.to_schema_dict(), baseline)
                signal = build_payment_integrity_signal(
                    r.payer, "CMS_MEDICARE", res["field_diffs"], res["mismatched_fields"], res["severity_score"]
                )
                session.add(
                    VariationFindingORM(
                        finding_id=f"PVM__{svc_key}__{r.payer}",
                        canonical_service_key=svc_key,
                        topic=canon.topic,
                        comparison_type="payer_vs_medicare",
                        payer_a=r.payer,
                        payer_b="CMS_MEDICARE",
                        record_a_id=r.record_id,
                        record_b_id=cms_rec.record_id if cms_rec else None,
                        severity_score=res["severity_score"],
                        weighted_risk_points=res["weighted_risk_points"],
                        mismatched_fields=res["mismatched_fields"],
                        field_diffs=res["field_diffs"],
                        payment_integrity_signal=signal,
                    )
                )
                pvm_count += 1

        # 2. Payer vs Payer pairs
        commercial_sorted = sorted(commercial, key=lambda x: x.payer)
        for ra, rb in combinations(commercial_sorted, 2):
            if ra.payer == rb.payer:
                continue
            res = compare_policy_dicts(ra.to_schema_dict(), rb.to_schema_dict())
            signal = build_payment_integrity_signal(
                ra.payer, rb.payer, res["field_diffs"], res["mismatched_fields"], res["severity_score"]
            )
            session.add(
                VariationFindingORM(
                    finding_id=f"PVP__{svc_key}__{ra.payer}__{rb.payer}",
                    canonical_service_key=svc_key,
                    topic=ra.policy_topic,
                    comparison_type="payer_vs_payer",
                    payer_a=ra.payer,
                    payer_b=rb.payer,
                    record_a_id=ra.record_id,
                    record_b_id=rb.record_id,
                    severity_score=res["severity_score"],
                    weighted_risk_points=res["weighted_risk_points"],
                    mismatched_fields=res["mismatched_fields"],
                    field_diffs=res["field_diffs"],
                    payment_integrity_signal=signal,
                )
            )
            pvp_count += 1

    session.commit()
    stats = {"payer_vs_medicare": pvm_count, "payer_vs_payer": pvp_count, "total_findings": pvm_count + pvp_count}
    logger.info("Variation engine complete", extra={"stage": "variation_engine", "extra_data": stats})
    return stats
