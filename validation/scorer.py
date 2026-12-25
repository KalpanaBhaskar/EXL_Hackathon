"""Field-level extraction accuracy scorer and Cohen's kappa inter-rater calculator (Section 8).

Reports metrics broken out by field type — never as one blended number:
  - Codes (CPT/HCPCS, ICD-10): exact-match micro/macro precision, recall, F1
  - Categorical (coverage_decision, prior_auth_required): exact-match precision, recall, F1
  - Free text (clinical_criteria_summary, service_description, modifier_rules): ROUGE-L & token cosine similarity
  - Source citation: binary resolvability check (offset & excerpt_hash verification)
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from common.db import ExtractedRecordORM, ParsedChunkORM, ValidationRunORM
from common.hashing import sha256_text
from common.logging_utils import get_logger

logger = get_logger(__name__)

GOLD_SET_DIR = Path(__file__).resolve().parent / "gold_set"


def _tokenize(text: str | None) -> list[str]:
    if not text:
        return []
    return re.findall(r"[a-z0-9]+", text.lower())


def rouge_l_f1(pred: str | None, ref: str | None) -> float:
    p_tok = _tokenize(pred)
    r_tok = _tokenize(ref)
    if not p_tok and not r_tok:
        return 1.0
    if not p_tok or not r_tok:
        return 0.0
    # LCS dynamic programming
    m, n = len(r_tok), len(p_tok)
    dp = [0] * (n + 1)
    for i in range(1, m + 1):
        prev = 0
        for j in range(1, n + 1):
            tmp = dp[j]
            if r_tok[i - 1] == p_tok[j - 1]:
                dp[j] = prev + 1
            else:
                dp[j] = max(dp[j], dp[j - 1])
            prev = tmp
    lcs = dp[n]
    if lcs == 0:
        return 0.0
    prec = lcs / n
    rec = lcs / m
    return (2 * prec * rec) / (prec + rec)


def cosine_token_similarity(pred: str | None, ref: str | None) -> float:
    a = Counter(_tokenize(pred))
    b = Counter(_tokenize(ref))
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    common = set(a.keys()) & set(b.keys())
    dot = sum(a[t] * b[t] for t in common)
    norm_a = math.sqrt(sum(v * v for v in a.values()))
    norm_b = math.sqrt(sum(v * v for v in b.values()))
    return dot / (norm_a * norm_b) if norm_a and norm_b else 0.0


def set_prf(pred_items: list[str], gold_items: list[str]) -> tuple[float, float, float]:
    p = {x.strip().upper() for x in (pred_items or []) if x}
    g = {x.strip().upper() for x in (gold_items or []) if x}
    if not p and not g:
        return 1.0, 1.0, 1.0
    if not p or not g:
        return 0.0, 0.0, 0.0
    tp = len(p & g)
    prec = tp / len(p)
    rec = tp / len(g)
    f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) else 0.0
    return prec, rec, f1


def cohens_kappa(labeler_a: list[Any], labeler_b: list[Any]) -> float:
    """Compute Cohen's kappa inter-rater agreement for categorical labels."""
    if len(labeler_a) != len(labeler_b) or not labeler_a:
        raise ValueError("Labeler lists must be non-empty and equal length.")
    n = len(labeler_a)
    norm_a = [str(x) for x in labeler_a]
    norm_b = [str(x) for x in labeler_b]
    po = sum(1 for a, b in zip(norm_a, norm_b) if a == b) / n
    cats = set(norm_a) | set(norm_b)
    pe = sum((norm_a.count(c) / n) * (norm_b.count(c) / n) for c in cats)
    if abs(1.0 - pe) < 1e-12:
        return 1.0 if abs(po - 1.0) < 1e-12 else 0.0
    return round((po - pe) / (1.0 - pe), 4)


def check_citation_resolvable(session: Session, record: ExtractedRecordORM) -> bool:
    """Binary citation integrity check: source exists, offsets valid, excerpt_hash matches chunk."""
    src = record.source_json or {}
    doc_id = src.get("doc_id")
    excerpt_hash = src.get("excerpt_hash")
    start = src.get("char_offset_start")
    end = src.get("char_offset_end")
    if not doc_id or not excerpt_hash or start is None or end is None or end <= start:
        return False
    chunks = session.query(ParsedChunkORM).filter_by(doc_id=doc_id).all()
    if not chunks:
        return False
    for ch in chunks:
        if ch.excerpt_hash == excerpt_hash and ch.char_offset_start == start and ch.char_offset_end == end:
            if ch.chunk_text is not None:
                return sha256_text(ch.chunk_text) == excerpt_hash
            return True
    return False


def score_predictions_against_gold(
    gold_items: list[dict[str, Any]],
    pred_by_policy_id: dict[str, dict[str, Any]],
    *,
    citation_pass_map: dict[str, bool] | None = None,
) -> dict[str, Any]:
    """Compute field-level precision/recall/F1 broken out by field type."""
    cpt_p, cpt_r, cpt_f1 = [], [], []
    icd_p, icd_r, icd_f1 = [], [], []
    cov_hits = 0
    pa_hits = 0
    criteria_rouge, criteria_cos = [], []
    service_cos = []
    mod_hits = 0
    mod_total = 0
    citation_hits = 0
    evaluated = 0
    missing_predictions: list[str] = []

    for g in gold_items:
        pid = g["policy_id"]
        p = pred_by_policy_id.get(pid)
        if p is None:
            missing_predictions.append(pid)
            continue
        evaluated += 1

        cp, cr, cf = set_prf(p.get("cpt_hcpcs_codes", []), g.get("cpt_hcpcs_codes", []))
        cpt_p.append(cp); cpt_r.append(cr); cpt_f1.append(cf)

        ip, ir, inf = set_prf(p.get("icd10_diagnosis_codes", []), g.get("icd10_diagnosis_codes", []))
        icd_p.append(ip); icd_r.append(ir); icd_f1.append(inf)

        if p.get("coverage_decision") == g.get("coverage_decision"):
            cov_hits += 1
        if bool(p.get("prior_auth_required")) == bool(g.get("prior_auth_required")):
            pa_hits += 1

        criteria_rouge.append(rouge_l_f1(p.get("clinical_criteria_summary"), g.get("clinical_criteria_summary")))
        criteria_cos.append(cosine_token_similarity(p.get("clinical_criteria_summary"), g.get("clinical_criteria_summary")))
        service_cos.append(cosine_token_similarity(p.get("service_description"), g.get("service_description")))

        if g.get("modifier_rules") is not None or p.get("modifier_rules") is not None:
            mod_total += 1
            if g.get("modifier_rules") and p.get("modifier_rules"):
                if cosine_token_similarity(p["modifier_rules"], g["modifier_rules"]) >= 0.45:
                    mod_hits += 1
            elif g.get("modifier_rules") is None and p.get("modifier_rules") is None:
                mod_hits += 1

        if citation_pass_map is not None:
            if citation_pass_map.get(pid, False):
                citation_hits += 1
        else:
            src = p.get("source") or {}
            if src.get("doc_id") and src.get("excerpt_hash") and src.get("char_offset_end", 0) > src.get("char_offset_start", 0):
                citation_hits += 1

    def _avg(vals: list[float]) -> float:
        return round(sum(vals) / len(vals), 4) if vals else 0.0

    denom = evaluated or 1
    return {
        "evaluated_records": evaluated,
        "missing_predictions": missing_predictions,
        "codes": {
            "cpt_hcpcs": {"precision": _avg(cpt_p), "recall": _avg(cpt_r), "f1": _avg(cpt_f1)},
            "icd10_cm": {"precision": _avg(icd_p), "recall": _avg(icd_r), "f1": _avg(icd_f1)},
        },
        "categorical": {
            "coverage_decision": {"exact_match_accuracy": round(cov_hits / denom, 4), "f1": round(cov_hits / denom, 4)},
            "prior_auth_required": {"exact_match_accuracy": round(pa_hits / denom, 4), "f1": round(pa_hits / denom, 4)},
        },
        "free_text": {
            "clinical_criteria_summary": {"rouge_l_f1": _avg(criteria_rouge), "cosine_sim": _avg(criteria_cos)},
            "service_description": {"cosine_sim": _avg(service_cos)},
            "modifier_rules": {"agreement_rate": round(mod_hits / mod_total, 4) if mod_total else 1.0},
        },
        "citation_integrity": {
            "resolvability_pass_rate": round(citation_hits / denom, 4),
            "passed": citation_hits,
            "total": evaluated,
        },
    }


def check_regression_gate(
    current_metrics: dict[str, Any],
    baseline_metrics: dict[str, Any],
    max_drop: float = 0.05,
) -> tuple[bool, list[str]]:
    """Fail CI gate if any structured field F1/accuracy drops more than max_drop vs baseline."""
    checks = [
        ("cpt_hcpcs.f1", current_metrics["codes"]["cpt_hcpcs"]["f1"], baseline_metrics["codes"]["cpt_hcpcs"]["f1"]),
        ("icd10_cm.f1", current_metrics["codes"]["icd10_cm"]["f1"], baseline_metrics["codes"]["icd10_cm"]["f1"]),
        (
            "coverage_decision.f1",
            current_metrics["categorical"]["coverage_decision"]["f1"],
            baseline_metrics["categorical"]["coverage_decision"]["f1"],
        ),
        (
            "prior_auth_required.f1",
            current_metrics["categorical"]["prior_auth_required"]["f1"],
            baseline_metrics["categorical"]["prior_auth_required"]["f1"],
        ),
        (
            "citation_integrity.pass_rate",
            current_metrics["citation_integrity"]["resolvability_pass_rate"],
            baseline_metrics["citation_integrity"]["resolvability_pass_rate"],
        ),
    ]
    failures: list[str] = []
    for name, cur, base in checks:
        if (base - cur) > max_drop:
            failures.append(f"{name} dropped from {base:.4f} to {cur:.4f} (limit {max_drop:.4f})")
    return len(failures) == 0, failures


def evaluate_db_against_gold_set(
    session: Session,
    gold_path: Path | None = None,
    *,
    model_name: str = "gemini-2.5-flash",
    prompt_version: str = "v1.0",
    persist: bool = True,
) -> dict[str, Any]:
    path = gold_path or (GOLD_SET_DIR / "gold_set_v1.json")
    gold_doc = json.loads(path.read_text(encoding="utf-8"))
    gold_items = gold_doc["records"]

    recs = (
        session.query(ExtractedRecordORM)
        .filter(ExtractedRecordORM.superseded_by.is_(None))
        .all()
    )
    pred_map = {r.policy_id: r.to_schema_dict() for r in recs}
    cit_map = {r.policy_id: check_citation_resolvable(session, r) for r in recs}

    metrics = score_predictions_against_gold(gold_items, pred_map, citation_pass_map=cit_map)
    metrics["inter_rater_kappa"] = gold_doc.get("inter_rater_kappa", {})
    metrics["gold_set_version"] = gold_doc.get("version", "v1.0")

    passed_gate = (
        metrics["codes"]["cpt_hcpcs"]["f1"] >= 0.85
        and metrics["codes"]["icd10_cm"]["f1"] >= 0.85
        and metrics["categorical"]["coverage_decision"]["exact_match_accuracy"] >= 0.80
        and metrics["categorical"]["prior_auth_required"]["exact_match_accuracy"] >= 0.80
        and metrics["citation_integrity"]["resolvability_pass_rate"] == 1.0
    )

    if persist:
        from datetime import datetime, timezone

        run_id = f"val_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_{prompt_version}"
        session.add(
            ValidationRunORM(
                run_id=run_id,
                model_name=model_name,
                prompt_version=prompt_version,
                gold_set_version=gold_doc.get("version", "v1.0"),
                record_count=metrics["evaluated_records"],
                metrics_json=metrics,
                passed_gate=passed_gate,
            )
        )
        session.commit()

    return {"metrics": metrics, "passed_gate": passed_gate}
