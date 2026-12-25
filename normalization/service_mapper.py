"""Canonical service crosswalk joining payer policies to the CMS Medicare NCD/LCD baseline."""

from __future__ import annotations

from sqlalchemy.orm import Session

from common.db import CanonicalServiceORM, ExtractedRecordORM, RefCMSPolicyORM
from common.logging_utils import get_logger

logger = get_logger(__name__)

# Deterministic canonical service registry mapping topic & CPT/HCPCS sets to CMS NCDs.
CANONICAL_SERVICE_DEFS: list[dict] = [
    {
        "canonical_service_key": "BARIATRIC_SURGERY_PRIMARY",
        "display_name": "Bariatric Surgery (Bypass & Sleeve)",
        "topic": "bariatric_surgery",
        "cpt_hcpcs_codes": ["43644", "43645", "43770", "43775"],
        "medicare_ncd_lcd_id": "NCD_100.1",
        "medicare_coverage_decision": "covered_with_criteria",
        "medicare_prior_auth_required": False,
        "medicare_frequency_limits": "One primary bariatric procedure per lifetime unless complication revision.",
        "medicare_icd10_codes": ["E66.01", "Z68.35", "Z68.41"],
        "medicare_modifier_rules": None,
        "medicare_coverage_summary": "CMS NCD 100.1 covers bariatric surgery for BMI >= 35 with at least one obesity-related comorbidity after unsuccessful medical therapy.",
    },
    {
        "canonical_service_key": "SLEEP_STUDIES_OSA",
        "display_name": "Sleep Studies & OSA Testing",
        "topic": "sleep_studies",
        "cpt_hcpcs_codes": ["95806", "95810", "95811", "G0399", "E0601"],
        "medicare_ncd_lcd_id": "NCD_240.4.1",
        "medicare_coverage_decision": "covered_with_criteria",
        "medicare_prior_auth_required": False,
        "medicare_frequency_limits": None,
        "medicare_icd10_codes": ["G47.33", "R06.83"],
        "medicare_modifier_rules": None,
        "medicare_coverage_summary": "CMS NCD 240.4.1 covers unattended home sleep testing and facility PSG to diagnose OSA when clinical symptoms are present.",
    },
    {
        "canonical_service_key": "GENETIC_TESTING_NGS",
        "display_name": "Next-Gen Sequencing (Solid Tumor)",
        "topic": "genetic_testing",
        "cpt_hcpcs_codes": ["81445", "81455", "81162"],
        "medicare_ncd_lcd_id": "NCD_90.2",
        "medicare_coverage_decision": "covered_with_criteria",
        "medicare_prior_auth_required": False,
        "medicare_frequency_limits": "Once per primary cancer unless new recurrence/progression.",
        "medicare_icd10_codes": ["C18.9", "C34.90", "C50.919"],
        "medicare_modifier_rules": None,
        "medicare_coverage_summary": "CMS NCD 90.2 covers FDA-approved NGS companion diagnostics once per advanced/metastatic cancer diagnosis.",
    },
    {
        "canonical_service_key": "LUMBAR_SPINAL_PROCEDURES",
        "display_name": "Lumbar Spinal Fusion & Decompression",
        "topic": "spinal_fusion",
        "cpt_hcpcs_codes": ["22558", "22612", "22630"],
        "medicare_ncd_lcd_id": "NCD_150.13",
        "medicare_coverage_decision": "covered_with_criteria",
        "medicare_prior_auth_required": False,
        "medicare_frequency_limits": None,
        "medicare_icd10_codes": ["M43.16", "M48.061", "M51.16"],
        "medicare_modifier_rules": None,
        "medicare_coverage_summary": "CMS covers selected lumbar decompression/fusion procedures under strict clinical criteria or Coverage with Evidence Development (NCD 150.13).",
    },
    {
        "canonical_service_key": "CARDIAC_REHAB_OUTPATIENT",
        "display_name": "Cardiac Rehabilitation (Outpatient)",
        "topic": "cardiac_rehab",
        "cpt_hcpcs_codes": ["93797", "93798"],
        "medicare_ncd_lcd_id": "NCD_20.10.1",
        "medicare_coverage_decision": "covered_with_criteria",
        "medicare_prior_auth_required": False,
        "medicare_frequency_limits": "Up to 36 sessions in 36 weeks (up to 72 with documented necessity).",
        "medicare_icd10_codes": ["I21.9", "I25.10", "I50.22"],
        "medicare_modifier_rules": None,
        "medicare_coverage_summary": "CMS NCD 20.10.1 covers outpatient cardiac rehab for qualifying heart failure and acute cardiac conditions.",
    },
    {
        "canonical_service_key": "ACUPUNCTURE_CHRONIC_LBP",
        "display_name": "Acupuncture for Chronic Low Back Pain",
        "topic": "acupuncture_clbp",
        "cpt_hcpcs_codes": ["97810", "97811", "97813"],
        "medicare_ncd_lcd_id": "NCD_30.3.3",
        "medicare_coverage_decision": "covered_with_criteria",
        "medicare_prior_auth_required": False,
        "medicare_frequency_limits": "Up to 12 visits in 90 days; additional 8 sessions if improving (max 20/year).",
        "medicare_icd10_codes": ["M54.50", "M54.59"],
        "medicare_modifier_rules": None,
        "medicare_coverage_summary": "CMS NCD 30.3.3 covers acupuncture for cLBP lasting >= 12 weeks up to 12 visits in 90 days, max 20 annually.",
    },
    {
        "canonical_service_key": "HYPERBARIC_OXYGEN_THERAPY",
        "display_name": "Hyperbaric Oxygen Therapy (HBOT)",
        "topic": "hyperbaric_oxygen",
        "cpt_hcpcs_codes": ["99183", "G0277"],
        "medicare_ncd_lcd_id": "NCD_20.29",
        "medicare_coverage_decision": "covered_with_criteria",
        "medicare_prior_auth_required": False,
        "medicare_frequency_limits": "Re-evaluate every 30 days.",
        "medicare_icd10_codes": ["E11.621", "L97.519", "M86.679"],
        "medicare_modifier_rules": None,
        "medicare_coverage_summary": "CMS NCD 20.29 covers HBOT for listed wound, osteomyelitis, and tissue ischemia indications.",
    },
    {
        "canonical_service_key": "DME_AIR_FLUIDIZED_BED",
        "display_name": "DME Air-Fluidized Pressure Bed",
        "topic": "dme_pressure_beds",
        "cpt_hcpcs_codes": ["E0194"],
        "medicare_ncd_lcd_id": "NCD_280.8",
        "medicare_coverage_decision": "covered_with_criteria",
        "medicare_prior_auth_required": False,
        "medicare_frequency_limits": "Monthly physician re-certification required.",
        "medicare_icd10_codes": ["L89.153", "L89.154"],
        "medicare_modifier_rules": "Modifier RR for DME rental.",
        "medicare_coverage_summary": "CMS NCD 280.8 covers air-fluidized beds for stage 3 or 4 pressure ulcers when conservative surfaces fail.",
    },
    {
        "canonical_service_key": "CGM_DIABETES_MONITORING",
        "display_name": "Diabetes CGM & Blood Glucose Monitoring",
        "topic": "cgm_diabetes",
        "cpt_hcpcs_codes": ["A4239", "E2103"],
        "medicare_ncd_lcd_id": "NCD_40.2",
        "medicare_coverage_decision": "covered_with_criteria",
        "medicare_prior_auth_required": False,
        "medicare_frequency_limits": "1 receiver per 3 years; monthly supply allowance.",
        "medicare_icd10_codes": ["E10.9", "E11.65", "E11.9"],
        "medicare_modifier_rules": "Modifier KX when criteria documentation is retained.",
        "medicare_coverage_summary": "CMS NCD 40.2 establishes baseline coverage for home blood glucose monitoring devices and supplies.",
    },
    {
        "canonical_service_key": "PET_IMAGING_ONCOLOGY",
        "display_name": "PET/CT Imaging (Oncology)",
        "topic": "pet_imaging",
        "cpt_hcpcs_codes": ["78815", "78816"],
        "medicare_ncd_lcd_id": "NCD_220.6.19",
        "medicare_coverage_decision": "covered_with_criteria",
        "medicare_prior_auth_required": False,
        "medicare_frequency_limits": None,
        "medicare_icd10_codes": ["C50.919", "C61", "C79.51"],
        "medicare_modifier_rules": None,
        "medicare_coverage_summary": "CMS NCD 220.6.19 covers NaF-18 PET for bone metastasis under CED/national policy rules.",
    },
    {
        "canonical_service_key": "VAGUS_NERVE_STIMULATION",
        "display_name": "Vagus Nerve Stimulation (VNS)",
        "topic": "vagus_nerve_stim",
        "cpt_hcpcs_codes": ["64568"],
        "medicare_ncd_lcd_id": "NCD_160.18",
        "medicare_coverage_decision": "covered_with_criteria",
        "medicare_prior_auth_required": False,
        "medicare_frequency_limits": None,
        "medicare_icd10_codes": ["F33.2", "G40.919"],
        "medicare_modifier_rules": None,
        "medicare_coverage_summary": "CMS NCD 160.18 covers VNS for medically refractory partial onset seizures and TRD under CED.",
    },
    {
        "canonical_service_key": "SCREENING_MAMMOGRAPHY",
        "display_name": "Screening Mammography",
        "topic": "mammography",
        "cpt_hcpcs_codes": ["77063", "77067"],
        "medicare_ncd_lcd_id": "NCD_220.4",
        "medicare_coverage_decision": "covered",
        "medicare_prior_auth_required": False,
        "medicare_frequency_limits": "Annual screening for eligible women aged 40+.",
        "medicare_icd10_codes": ["Z12.31"],
        "medicare_modifier_rules": None,
        "medicare_coverage_summary": "CMS NCD 220.4 covers preventive screening mammography annually for women age 40 and older.",
    },
    {
        "canonical_service_key": "MODIFIER_25_EM_BUNDLING",
        "display_name": "Modifier 25 Same-Day E&M + Procedure",
        "topic": "modifier_25",
        "cpt_hcpcs_codes": ["20610", "99213", "99214"],
        "medicare_ncd_lcd_id": "NCCI_PTP_20610_EM",
        "medicare_coverage_decision": "covered_with_criteria",
        "medicare_prior_auth_required": False,
        "medicare_frequency_limits": None,
        "medicare_icd10_codes": ["M17.11", "M25.561"],
        "medicare_modifier_rules": "Modifier 25 required on E&M code for significant, separately identifiable service.",
        "medicare_coverage_summary": "Medicare NCCI PTP edit bundles E&M with minor procedure 20610 unless Modifier 25 documents a distinct service.",
    },
]


def resolve_canonical_service_key(cpt_codes: list[str], topic: str) -> str:
    """Resolve a payer record deterministically to one canonical service key.

    Matches first by highest CPT/HCPCS code overlap (>=1 shared code), falling back to topic tag.
    """
    code_set = {c.strip().upper() for c in (cpt_codes or []) if c}
    best_key: str | None = None
    best_overlap = 0

    for svc in CANONICAL_SERVICE_DEFS:
        overlap = len(code_set & set(svc["cpt_hcpcs_codes"]))
        if overlap > best_overlap:
            best_overlap = overlap
            best_key = svc["canonical_service_key"]
        elif overlap == best_overlap and overlap > 0 and svc["topic"] == topic:
            best_key = svc["canonical_service_key"]

    if best_key is not None:
        return best_key

    for svc in CANONICAL_SERVICE_DEFS:
        if svc["topic"] == topic:
            return svc["canonical_service_key"]

    return f"UNMAPPED_{topic.upper()}"


def run_normalization(session: Session) -> dict[str, int]:
    """Upsert canonical_services (enriched with real CMS NCD summaries) and map extracted records."""
    svc_count = 0
    for svc in CANONICAL_SERVICE_DEFS:
        data = dict(svc)
        cms_id = data.get("medicare_ncd_lcd_id")
        if cms_id and cms_id.startswith("NCD_"):
            cms_ref = session.get(RefCMSPolicyORM, cms_id)
            if cms_ref and cms_ref.summary_text:
                data["medicare_coverage_summary"] = cms_ref.summary_text[:600]

        existing = session.get(CanonicalServiceORM, data["canonical_service_key"])
        if existing is None:
            session.add(CanonicalServiceORM(**data))
        else:
            for k, v in data.items():
                setattr(existing, k, v)
        svc_count += 1

    records = session.query(ExtractedRecordORM).all()
    mapped = 0
    for rec in records:
        key = resolve_canonical_service_key(list(rec.cpt_hcpcs_codes or []), rec.policy_topic)
        rec.canonical_service_key = key
        mapped += 1

        # Also update canonical baseline fields from live CMS extracted record if present
        if rec.payer == "CMS_MEDICARE" and rec.superseded_by is None and rec.review_status == "approved":
            canon = session.get(CanonicalServiceORM, key)
            if canon is not None:
                canon.medicare_coverage_decision = rec.coverage_decision
                canon.medicare_prior_auth_required = bool(rec.prior_auth_required)
                if rec.frequency_limits:
                    canon.medicare_frequency_limits = rec.frequency_limits
                if rec.icd10_diagnosis_codes:
                    canon.medicare_icd10_codes = sorted(set(canon.medicare_icd10_codes or []) | set(rec.icd10_diagnosis_codes))
                if rec.modifier_rules:
                    canon.medicare_modifier_rules = rec.modifier_rules
                if rec.clinical_criteria_summary:
                    canon.medicare_coverage_summary = rec.clinical_criteria_summary

    session.commit()
    result = {"canonical_services": svc_count, "records_mapped": mapped}
    logger.info("Normalization complete", extra={"stage": "normalization", "extra_data": result})
    return result
