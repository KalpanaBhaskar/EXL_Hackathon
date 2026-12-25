"""Deterministic severity scoring (1-5) weighted by payment-integrity impact (Section 9)."""

from __future__ import annotations

from typing import Any

SEVERITY_WEIGHTS: dict[str, float] = {
    "coverage_decision": 5.0,
    "prior_auth_required": 4.0,
    "frequency_limits": 3.0,
    "icd10_diagnosis_codes": 3.0,
    "modifier_rules": 2.0,
    "clinical_criteria_summary": 2.0,
}

MAX_WEIGHT = sum(SEVERITY_WEIGHTS.values())  # 19.0


def compute_severity_score(field_diffs: dict[str, dict[str, Any]]) -> tuple[int, float, list[str]]:
    """Return (severity_1_to_5, weighted_risk_points, mismatched_fields).

    Deterministic mapping:
      0 points       -> 1 (Aligned / negligible variance)
      (0, 3] points  -> 2 (Low — wording/modifier/minor dx delta)
      (3, 6] points  -> 3 (Moderate — frequency or ICD-10 gap)
      (6, 10] points -> 4 (High — PA or multi-field discrepancy)
      > 10 points    -> 5 (Critical — coverage decision conflict + compound gaps)
    """
    points = 0.0
    mismatched: list[str] = []

    for field, weight in SEVERITY_WEIGHTS.items():
        diff = field_diffs.get(field) or {}
        if not diff.get("mismatch"):
            continue
        mismatched.append(field)
        if field == "icd10_diagnosis_codes":
            # Scale proportionally by (1 - jaccard) so minor differences weigh less
            overlap = float(diff.get("jaccard_overlap", 0.0))
            points += weight * max(0.35, 1.0 - overlap)
        elif field in {"clinical_criteria_summary", "frequency_limits", "modifier_rules"}:
            sim = float(diff.get("similarity", 0.0))
            points += weight * max(0.35, 1.0 - sim)
        else:
            points += weight

    # Escalate pure coverage decision mismatch to at least severity 4
    cov_mismatch = "coverage_decision" in mismatched
    if points == 0.0:
        sev = 1
    elif cov_mismatch and points >= 7.0:
        sev = 5
    elif cov_mismatch or points > 6.0:
        sev = 4
    elif points > 3.0:
        sev = 3
    else:
        sev = 2

    return sev, round(points, 2), mismatched


def build_payment_integrity_signal(
    payer_a: str,
    payer_b: str,
    field_diffs: dict[str, dict[str, Any]],
    mismatched: list[str],
    severity: int,
) -> str:
    if not mismatched:
        return f"{payer_a} and {payer_b} are aligned across tracked policy dimensions."
    parts: list[str] = []
    if "coverage_decision" in mismatched:
        d = field_diffs["coverage_decision"]
        parts.append(f"Coverage conflict ({payer_a}: {d['a']} vs {payer_b}: {d['b']})")
    if "prior_auth_required" in mismatched:
        d = field_diffs["prior_auth_required"]
        parts.append(f"PA mismatch ({payer_a}: {d['a']} vs {payer_b}: {d['b']})")
    if "frequency_limits" in mismatched:
        parts.append("Frequency/session limit variance")
    if "icd10_diagnosis_codes" in mismatched:
        ov = field_diffs["icd10_diagnosis_codes"]["jaccard_overlap"]
        parts.append(f"ICD-10 eligibility gap (Jaccard={ov:.2f})")
    if "modifier_rules" in mismatched:
        parts.append("Modifier billing rule divergence")
    if "clinical_criteria_summary" in mismatched:
        sim = field_diffs["clinical_criteria_summary"]["similarity"]
        parts.append(f"Clinical criteria wording gap (sim={sim:.2f})")

    prefix = {5: "CRITICAL AUDIT SIGNAL", 4: "HIGH VARIANCE", 3: "MODERATE VARIANCE", 2: "LOW VARIANCE"}.get(severity, "ALIGNED")
    return f"{prefix}: " + "; ".join(parts) + "."
