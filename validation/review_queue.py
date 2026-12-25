"""Human review queue management for low-confidence or hallucination-flagged records."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.orm import Session

from common.db import ExtractedRecordORM


def list_review_queue(session: Session, include_quarantined: bool = True) -> list[ExtractedRecordORM]:
    statuses = ["pending", "quarantined"] if include_quarantined else ["pending"]
    return (
        session.query(ExtractedRecordORM)
        .filter(ExtractedRecordORM.review_status.in_(statuses))
        .order_by(ExtractedRecordORM.extraction_confidence.asc())
        .all()
    )


def submit_review_decision(
    session: Session,
    record_id: str,
    *,
    action: str,
    reviewer: str,
    override_coverage_decision: str | None = None,
    override_prior_auth: bool | None = None,
    notes: str | None = None,
) -> ExtractedRecordORM:
    """Approve or reject a queued record with full audit trail."""
    rec = session.get(ExtractedRecordORM, record_id)
    if rec is None:
        raise ValueError(f"Record '{record_id}' not found.")
    if action not in {"approve", "reject"}:
        raise ValueError("action must be 'approve' or 'reject'.")

    if override_coverage_decision is not None:
        rec.coverage_decision = override_coverage_decision
    if override_prior_auth is not None:
        rec.prior_auth_required = bool(override_prior_auth)
    if notes:
        rec.quarantine_reason = notes

    rec.reviewed_by = reviewer
    rec.reviewed_at = datetime.now(timezone.utc).isoformat()
    if action == "approve":
        rec.needs_human_review = False
        rec.review_status = "approved"
    else:
        rec.needs_human_review = True
        rec.review_status = "rejected"

    session.commit()
    return rec
