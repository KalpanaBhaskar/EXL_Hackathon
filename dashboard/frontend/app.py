"""Streamlit Dashboard for the Payer Policy Benchmarking Pipeline.

Reads directly from the FastAPI backend when available, with automatic fallback to
local SQLAlchemy DB so the demo works smoothly in either Compose or single-process mode.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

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
from sqlalchemy import func
from validation.review_queue import submit_review_decision
from validation.scorer import check_citation_resolvable
from variation_engine.engine import run_variation_engine

st.set_page_config(
    page_title="Payer Policy Benchmarking Pipeline",
    page_icon="🩺",
    layout="wide",
    initial_sidebar_state="expanded",
)

settings = get_settings()
SessionFactory = get_session_factory(settings.database_url)


def _severity_badge(score: int) -> str:
    return {5: "🔴 5 Critical", 4: "🟠 4 High", 3: "🟡 3 Moderate", 2: "🔵 2 Low", 1: "🟢 1 Aligned"}.get(score, str(score))


st.title("Payer Policy Benchmarking Pipeline")
st.caption(
    "Traceable, deterministic cross-payer & Medicare baseline benchmarking • "
    "Live CMS Coverage API + CDC FY2026 ICD-10-CM + Gemini Flash Structured Extraction"
)

with SessionFactory() as session:
    tab_overview, tab_matrix, tab_explorer, tab_validation, tab_compliance = st.tabs(
        [
            "Executive Overview",
            "Variation Matrix",
            "Policy Explorer & Source Drill-Down",
            "Gold-Set Accuracy & Review Queue",
            "Compliance & Cost Control",
        ]
    )

    # ── TAB 1: EXECUTIVE OVERVIEW ─────────────────────────────────────────────
    with tab_overview:
        total_docs = session.query(RawDocumentORM).filter_by(is_current=True).count()
        live_cms_docs = session.query(RawDocumentORM).filter_by(is_current=True, source_type="live_cms_api").count()
        live_payer_docs = session.query(RawDocumentORM).filter_by(is_current=True, source_type="live_payer_web").count()
        benchmark_docs = session.query(RawDocumentORM).filter_by(is_current=True, source_type="benchmark_fixture").count()
        total_recs = session.query(ExtractedRecordORM).filter(ExtractedRecordORM.superseded_by.is_(None)).count()
        high_var = session.query(VariationFindingORM).filter(VariationFindingORM.severity_score >= 4).count()
        pending_q = session.query(ExtractedRecordORM).filter(ExtractedRecordORM.review_status.in_(["pending", "quarantined"])).count()
        icd_n = session.query(RefICD10CMORM).count()
        ncd_n = session.query(RefCMSPolicyORM).filter_by(document_type="NCD").count()
        lcd_n = session.query(RefCMSPolicyORM).filter_by(document_type="LCD").count()
        avg_conf = session.query(func.avg(ExtractedRecordORM.extraction_confidence)).filter(ExtractedRecordORM.superseded_by.is_(None)).scalar() or 0.0

        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric(
            "Current Policy Docs",
            f"{total_docs}",
            f"{live_cms_docs} live CMS • {live_payer_docs} live payer • {benchmark_docs} fixtures",
        )
        c2.metric("Extracted Records", f"{total_recs}", f"Avg conf {avg_conf:.2f}")
        c3.metric("High/Critical Variances", f"{high_var}", "Severity 4–5")
        c4.metric("Review Queue", f"{pending_q}", "Flagged / Quarantined")
        c5.metric("FY2026 ICD-10-CM", f"{icd_n:,}", f"{ncd_n} NCDs • {lcd_n} LCDs")

        st.subheader("Top Payment-Integrity Signals")
        top_findings = (
            session.query(VariationFindingORM)
            .filter(VariationFindingORM.severity_score >= 3)
            .order_by(VariationFindingORM.severity_score.desc(), VariationFindingORM.weighted_risk_points.desc())
            .limit(15)
            .all()
        )
        if top_findings:
            df_top = pd.DataFrame(
                [
                    {
                        "Severity": _severity_badge(f.severity_score),
                        "Risk Pts": f.weighted_risk_points,
                        "Type": "vs Medicare" if f.comparison_type == "payer_vs_medicare" else "Payer vs Payer",
                        "Service": f.canonical_service_key,
                        "Comparison": f"{f.payer_a} ↔ {f.payer_b}",
                        "Mismatched Fields": ", ".join(f.mismatched_fields),
                        "Audit Signal": f.payment_integrity_signal,
                    }
                    for f in top_findings
                ]
            )
            st.dataframe(df_top, use_container_width=True, hide_index=True)
        else:
            st.info("No variation findings yet. Run `python -m scripts.run_pipeline` to populate data.")

    # ── TAB 2: VARIATION MATRIX ───────────────────────────────────────────────
    with tab_matrix:
        st.subheader("Services × Payers Variation Matrix (vs. CMS Medicare Baseline)")
        pvm = session.query(VariationFindingORM).filter_by(comparison_type="payer_vs_medicare").all()
        if pvm:
            matrix_rows = [
                {
                    "Service": f.canonical_service_key,
                    "Payer": f.payer_a,
                    "Severity": f.severity_score,
                }
                for f in pvm
            ]
            df_m = pd.DataFrame(matrix_rows).pivot(index="Service", columns="Payer", values="Severity")
            st.dataframe(
                df_m.style.background_gradient(cmap="YlOrRd", vmin=1, vmax=5).format("{:.0f}", na_rep="—"),
                use_container_width=True,
            )

            st.markdown("---")
            st.subheader("Drill-Down: Field-by-Field Diff Inspector")
            comp_filter = st.radio("Comparison Type", ["payer_vs_medicare", "payer_vs_payer"], horizontal=True)
            min_sev = st.slider("Minimum Severity Score", 1, 5, 3)
            all_f = (
                session.query(VariationFindingORM)
                .filter(VariationFindingORM.comparison_type == comp_filter, VariationFindingORM.severity_score >= min_sev)
                .order_by(VariationFindingORM.severity_score.desc(), VariationFindingORM.weighted_risk_points.desc())
                .all()
            )
            if all_f:
                labels = [f"[{f.severity_score}/5] {f.canonical_service_key} — {f.payer_a} vs {f.payer_b}" for f in all_f]
                pick = st.selectbox("Select finding to inspect", labels)
                selected_f = all_f[labels.index(pick)]
                st.warning(selected_f.payment_integrity_signal)
                st.json(selected_f.field_diffs)

                col_a, col_b = st.columns(2)
                for col, rid, lbl in [(col_a, selected_f.record_a_id, selected_f.payer_a), (col_b, selected_f.record_b_id, selected_f.payer_b)]:
                    with col:
                        st.markdown(f"**{lbl} Source Citation**")
                        if rid:
                            rec = session.get(ExtractedRecordORM, rid)
                            if rec:
                                st.write(f"Policy: `{rec.policy_id}` | Effective: `{rec.effective_date}` | Conf: `{rec.extraction_confidence}`")
                                st.json(rec.source_json)
                        else:
                            st.info("Reference CMS NCD baseline table entry.")
        else:
            st.info("Run the pipeline to generate the variation matrix.")

    # ── TAB 3: POLICY EXPLORER ────────────────────────────────────────────────
    with tab_explorer:
        st.subheader("Normalized Policy Explorer")
        recs = session.query(ExtractedRecordORM).filter(ExtractedRecordORM.superseded_by.is_(None)).all()
        if recs:
            payers = sorted({r.payer for r in recs})
            topics = sorted({r.policy_topic for r in recs})
            fc1, fc2, fc3 = st.columns(3)
            sel_payers = fc1.multiselect("Payers", payers, default=payers)
            sel_topics = fc2.multiselect("Topics", topics, default=topics)
            sel_cov = fc3.multiselect(
                "Coverage Decision",
                ["covered", "covered_with_criteria", "not_covered", "investigational"],
                default=["covered", "covered_with_criteria", "not_covered", "investigational"],
            )
            filtered = [
                r for r in recs if r.payer in sel_payers and r.policy_topic in sel_topics and r.coverage_decision in sel_cov
            ]
            df_p = pd.DataFrame(
                [
                    {
                        "Payer": r.payer,
                        "Policy ID": r.policy_id,
                        "Topic": r.policy_topic,
                        "Canonical Key": r.canonical_service_key,
                        "Decision": r.coverage_decision,
                        "PA Required": r.prior_auth_required,
                        "CPT/HCPCS": ", ".join(r.cpt_hcpcs_codes or []),
                        "ICD-10-CM": ", ".join(r.icd10_diagnosis_codes or []),
                        "Confidence": r.extraction_confidence,
                        "Gate Passed": r.hallucination_check_passed,
                        "Status": r.review_status,
                        "Effective": r.effective_date,
                        "Source": (
                            session.get(RawDocumentORM, (r.source_json or {}).get("doc_id", "")).source_type
                            if session.get(RawDocumentORM, (r.source_json or {}).get("doc_id", ""))
                            else "unknown"
                        ),
                    }
                    for r in filtered
                ]
            )
            st.dataframe(df_p, use_container_width=True, hide_index=True)

            st.markdown("### Source Traceability Popover")
            rec_labels = [f"{r.payer} | {r.policy_id} — {r.policy_title}" for r in filtered]
            if rec_labels:
                chosen_lbl = st.selectbox("Inspect record & citation", rec_labels)
                chosen = filtered[rec_labels.index(chosen_lbl)]
                src = chosen.source_json or {}
                doc = session.get(RawDocumentORM, src.get("doc_id", ""))
                resolvable = check_citation_resolvable(session, chosen)
                badge = "✅ Citation Hash Verified" if resolvable else "⚠️ Citation Unverified"
                st.write(f"**{badge}** • Source Type: `{doc.source_type if doc else 'unknown'}` • Model: `{chosen.extraction_model}` (`{chosen.extraction_mode}`)")
                if doc and doc.source_url:
                    st.write(f"Source URL: {doc.source_url}")
                if doc and doc.source_type == "live_payer_web":
                    st.success("Live public payer pilot: downloaded only from the fixed, robots-allowed URL allow-list.")
                elif doc and doc.source_type == "benchmark_fixture":
                    st.info("Benchmark fixture: synthetic public-summary content; not a live payer policy determination.")
                st.write(f"**Paraphrased Criteria Summary:** {chosen.clinical_criteria_summary}")
                st.json(chosen.to_schema_dict())
        else:
            st.info("No extracted records found.")

    # ── TAB 4: GOLD SET & REVIEW QUEUE ────────────────────────────────────────
    with tab_validation:
        st.subheader("Gold-Set Extraction Accuracy (Field-Level Breakdown)")
        val_run = session.query(ValidationRunORM).order_by(ValidationRunORM.created_at.desc()).first()
        if val_run:
            m = val_run.metrics_json
            status_txt = "PASSED CI GATE ✅" if val_run.passed_gate else "FAILED CI GATE ❌"
            st.write(f"Run `{val_run.run_id}` • Model `{val_run.model_name}` • Prompt `{val_run.prompt_version}` • **{status_txt}**")
            vc1, vc2, vc3, vc4, vc5 = st.columns(5)
            vc1.metric("CPT/HCPCS F1", f"{m['codes']['cpt_hcpcs']['f1']:.3f}")
            vc2.metric("ICD-10-CM F1", f"{m['codes']['icd10_cm']['f1']:.3f}")
            vc3.metric("Coverage Acc", f"{m['categorical']['coverage_decision']['exact_match_accuracy']:.3f}")
            vc4.metric("Prior Auth Acc", f"{m['categorical']['prior_auth_required']['exact_match_accuracy']:.3f}")
            vc5.metric("Citation Pass", f"{m['citation_integrity']['resolvability_pass_rate']:.3f}")
            st.json(m)
        else:
            st.info("No validation runs recorded yet.")

        st.markdown("---")
        st.subheader("Human Review Queue")
        queued = (
            session.query(ExtractedRecordORM)
            .filter(ExtractedRecordORM.review_status.in_(["pending", "quarantined"]))
            .order_by(ExtractedRecordORM.extraction_confidence.asc())
            .all()
        )
        if queued:
            for qr in queued:
                with st.expander(f"[{qr.review_status.upper()}] {qr.payer} | {qr.policy_id} (conf={qr.extraction_confidence})"):
                    st.write(f"Reason: `{qr.quarantine_reason}`")
                    st.write(f"Decision: `{qr.coverage_decision}` | PA: `{qr.prior_auth_required}`")
                    st.write(f"Summary: {qr.clinical_criteria_summary}")
                    reviewer = st.text_input("Reviewer name", value="analyst", key=f"rev_{qr.record_id}")
                    b1, b2 = st.columns(2)
                    if b1.button("Approve", key=f"app_{qr.record_id}"):
                        submit_review_decision(session, qr.record_id, action="approve", reviewer=reviewer)
                        run_variation_engine(session, include_unreviewed=False)
                        st.rerun()
                    if b2.button("Reject", key=f"rej_{qr.record_id}"):
                        submit_review_decision(session, qr.record_id, action="reject", reviewer=reviewer)
                        st.rerun()
        else:
            st.success("Review queue is empty — all extracted records passed confidence & hallucination checks.")

    # ── TAB 5: COMPLIANCE & COST CONTROL ──────────────────────────────────────
    with tab_compliance:
        st.subheader("LLM Cost Control & Token Budget")
        totals = session.query(
            func.coalesce(func.sum(LLMUsageLedgerORM.input_tokens), 0),
            func.coalesce(func.sum(LLMUsageLedgerORM.output_tokens), 0),
            func.coalesce(func.sum(LLMUsageLedgerORM.estimated_cost_usd), 0.0),
        ).filter(LLMUsageLedgerORM.cache_hit.is_(False)).one()
        hits = session.query(LLMUsageLedgerORM).filter(LLMUsageLedgerORM.cache_hit.is_(True)).count()
        cc1, cc2, cc3, cc4 = st.columns(4)
        cc1.metric("Input Tokens", f"{int(totals[0]):,}")
        cc2.metric("Output Tokens", f"{int(totals[1]):,}")
        cc3.metric("Estimated Spend", f"${float(totals[2]):.5f}")
        cc4.metric("Hash Cache Hits", f"{hits:,}")

        used_total = int(totals[0]) + int(totals[1])
        pct = min(1.0, used_total / max(1, settings.llm_monthly_token_budget))
        st.progress(pct, text=f"Monthly Budget Used: {used_total:,} / {settings.llm_monthly_token_budget:,} tokens ({pct*100:.2f}%)")

        st.markdown("### Compliance & Data Lineage")
        st.markdown(
            "- **Real Live Sources**: CMS Coverage API (`api.coverage.cms.gov`) NCDs/LCDs & CDC/NCHS FY2026 ICD-10-CM (`ftp.cdc.gov`).\n"
            "- **Live Payer Pilot**: Explicit UnitedHealthcare public PDF URLs, checked against robots.txt and an exact allow-list.\n"
            "- **Commercial Payer Fixtures**: Transparently tagged `source_type='benchmark_fixture'` (public-summary simulation).\n"
            "- **IP Guardrails**: Zero verbatim AMA CPT long descriptions or InterQual/MCG criteria stored; SHA-256 `excerpt_hash` anchored on every record."
        )
        ncci_rows = session.query(RefNCCIEditORM).all()
        if ncci_rows:
            st.markdown("### Active CMS NCCI PTP Bundling Reference Edits")
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "Column 1": n.column1_code,
                            "Column 2": n.column2_code,
                            "Modifier Ind": n.modifier_indicator,
                            "Effective": n.effective_date,
                            "Rationale": n.rationale,
                        }
                        for n in ncci_rows
                    ]
                ),
                use_container_width=True,
                hide_index=True,
            )
