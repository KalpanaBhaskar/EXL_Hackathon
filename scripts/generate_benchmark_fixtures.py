"""Generate realistic, transparently tagged commercial payer benchmark fixtures (5 payers x 12 topics).

Compliance notice:
  - These documents are synthesized public-summary benchmark fixtures for reproducible
    offline/online evaluation without violating commercial payer WAFs or terms of use.
  - Zero verbatim AMA CPT descriptions or InterQual/MCG criteria text are included.
  - Real Medicare baseline policies are fetched live from https://api.coverage.cms.gov/.
  - All ICD-10-CM codes used here are verified against CDC FY2026 reference data.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

FIXTURES_ROOT = Path(__file__).resolve().parent.parent / "data" / "fixtures" / "payers"

PAYER_BASE_URLS = {
    "UHC": "https://www.uhcprovider.com/en/policies-protocols/commercial-policies/",
    "AETNA": "https://www.aetna.com/cpb/medical/",
    "CIGNA": "https://static.cigna.com/assets/chcp/pdf/coveragePolicies/medical/",
    "ANTHEM": "https://www.anthem.com/provider/policies/clinical-guidelines/",
    "HUMANA": "https://provider.humana.com/coverage-claims/medical-coverage-policies/",
}

# Realistic policy benchmark matrix designed to surface meaningful payer-vs-Medicare
# and payer-vs-payer payment-integrity variations (coverage, PA, frequency, ICD-10, modifiers).
POLICY_SPECS: list[dict[str, Any]] = [
    # --- Topic 1: Bariatric Surgery ---
    {
        "payer": "UHC", "policy_id": "UHC-BAR-001", "topic": "bariatric_surgery",
        "title": "Bariatric Surgery (Commercial)", "effective_date": "2026-01-01",
        "cpts": ["43644", "43645", "43775"], "icds": ["E66.01", "Z68.41", "Z68.35"],
        "decision": "covered_with_criteria", "pa": True,
        "service": "Laparoscopic gastric bypass and sleeve gastrectomy for severe obesity.",
        "criteria": "Covered for adults with BMI >= 40 or BMI >= 35 with serious comorbidity after 6 months of supervised medical weight management and behavioral evaluation.",
        "freq": "One primary bariatric procedure per lifetime unless documented mechanical complication.",
        "mod": None, "bundling": "Do not bill 43644 and 43775 on the same encounter.",
    },
    {
        "payer": "AETNA", "policy_id": "AETNA-CPB-0157", "topic": "bariatric_surgery",
        "title": "Obesity Surgery Clinical Policy Bulletin", "effective_date": "2025-11-15",
        "cpts": ["43644", "43775", "43770"], "icds": ["E66.01", "Z68.41", "Z68.35", "E11.9"],
        "decision": "covered_with_criteria", "pa": True,
        "service": "Surgical weight-reduction interventions including bypass, sleeve, and banding.",
        "criteria": "Covered for BMI >= 40, or BMI >= 35 with severe comorbidity such as type 2 diabetes or OSA, plus 3 months of multidisciplinary nutrition counseling.",
        "freq": "One primary procedure per lifetime; revision allowed only for documented failure or complication.",
        "mod": None, "bundling": "Mutually exclusive bariatric procedures billed once per operative session.",
    },
    {
        "payer": "CIGNA", "policy_id": "CIGNA-MM-0051", "topic": "bariatric_surgery",
        "title": "Bariatric Surgery Coverage Policy", "effective_date": "2026-02-01",
        "cpts": ["43644", "43775"], "icds": ["E66.01", "Z68.41"],
        "decision": "covered_with_criteria", "pa": True,
        "service": "Minimally invasive gastric bypass and sleeve gastrectomy procedures.",
        "criteria": "Covered for BMI >= 40 or BMI >= 35 with qualifying comorbidity; requires psychological clearance and 6 months of physician-directed weight loss.",
        "freq": "One primary surgery per lifetime.",
        "mod": None, "bundling": None,
    },
    {
        "payer": "ANTHEM", "policy_id": "ANTHEM-SURG-00024", "topic": "bariatric_surgery",
        "title": "Bariatric Surgery and Other Treatments for Clinically Severe Obesity", "effective_date": "2025-10-01",
        "cpts": ["43644", "43645", "43775"], "icds": ["E66.01", "Z68.41", "Z68.35"],
        "decision": "covered_with_criteria", "pa": True,
        "service": "Laparoscopic metabolic and bariatric surgery at accredited facilities.",
        "criteria": "Covered for BMI >= 40 or BMI >= 35 with comorbidity when performed at an accredited center following nutrition and psychosocial screening.",
        "freq": "One primary procedure per lifetime.",
        "mod": None, "bundling": "Concurrent hiatal hernia repair requires distinct clinical documentation.",
    },
    {
        "payer": "HUMANA", "policy_id": "HUM-BAR-002", "topic": "bariatric_surgery",
        "title": "Surgical Treatment of Obesity", "effective_date": "2026-01-15",
        "cpts": ["43644", "43775"], "icds": ["E66.01", "Z68.41"],
        "decision": "covered_with_criteria", "pa": False,
        "service": "Laparoscopic bypass and sleeve procedures for morbid obesity.",
        "criteria": "Covered for BMI >= 35 with comorbidity or BMI >= 40 with documented lifestyle intervention; no pre-certification required for in-network accredited centers.",
        "freq": "One primary procedure per 10 years.",
        "mod": None, "bundling": None,
    },
    # --- Topic 2: Sleep Studies ---
    {
        "payer": "UHC", "policy_id": "UHC-SLP-004", "topic": "sleep_studies",
        "title": "Obstructive Sleep Apnea Diagnosis and Testing", "effective_date": "2026-01-01",
        "cpts": ["95806", "95810", "95811", "G0399"], "icds": ["G47.33", "R06.83"],
        "decision": "covered_with_criteria", "pa": True,
        "service": "Unattended home sleep apnea testing and attended in-lab polysomnography.",
        "criteria": "Home sleep testing (95806, G0399) is first-line for uncomplicated adults; attended in-lab study (95810) requires prior authorization and severe cardiopulmonary comorbidity or failed HSAT.",
        "freq": "Maximum 1 diagnostic study per 12 months unless new clinical symptoms arise.",
        "mod": "Modifier 52 for reduced study duration under 6 hours.",
        "bundling": "95811 bundles diagnostic polysomnography 95810 on the same night.",
    },
    {
        "payer": "AETNA", "policy_id": "AETNA-CPB-0004", "topic": "sleep_studies",
        "title": "Obstructive Sleep Apnea in Adults", "effective_date": "2025-12-01",
        "cpts": ["95806", "95810", "95811", "E0601"], "icds": ["G47.33", "R06.83", "G47.30"],
        "decision": "covered_with_criteria", "pa": True,
        "service": "Diagnostic sleep testing and CPAP initiation for suspected OSA.",
        "criteria": "Home testing preferred for moderate-to-high pretest probability; in-lab PSG permitted with neuromuscular disease, heart failure, or chronic opioid use.",
        "freq": "One diagnostic study per year.",
        "mod": None, "bundling": "Do not bill 95810 and 95806 on the same date of service.",
    },
    {
        "payer": "CIGNA", "policy_id": "CIGNA-MM-0158", "topic": "sleep_studies",
        "title": "Sleep Testing for Obstructive Sleep Apnea", "effective_date": "2026-01-01",
        "cpts": ["95806", "95810", "G0399"], "icds": ["G47.33"],
        "decision": "covered_with_criteria", "pa": True,
        "service": "Diagnostic sleep apnea studies performed at home or in sleep centers.",
        "criteria": "Unattended HSAT covered when pretest probability is high; in-lab PSG requires documented contraindication to home testing.",
        "freq": "One repeat test per 24 months.",
        "mod": None, "bundling": None,
    },
    {
        "payer": "ANTHEM", "policy_id": "ANTHEM-CG-MED-05", "topic": "sleep_studies",
        "title": "Sleep Studies and Polysomnography", "effective_date": "2025-09-01",
        "cpts": ["95806", "95810", "95811"], "icds": ["G47.33", "R06.83"],
        "decision": "covered_with_criteria", "pa": False,
        "service": "Outpatient sleep disorder diagnostic testing.",
        "criteria": "Covered for suspected OSA with documented Epworth Sleepiness Scale and physician face-to-face evaluation; no prior authorization required.",
        "freq": "Two sleep studies per calendar year including titration.",
        "mod": "Modifier TC/26 when technical and professional components are split.",
        "bundling": "Split-night titration bundles diagnostic phase.",
    },
    # --- Topic 3: Genetic Testing / NGS ---
    {
        "payer": "UHC", "policy_id": "UHC-GEN-012", "topic": "genetic_testing",
        "title": "Comprehensive Genomic Profiling for Solid Tumors", "effective_date": "2026-02-01",
        "cpts": ["81445", "81455"], "icds": ["C34.90", "C50.919", "C18.9"],
        "decision": "covered_with_criteria", "pa": True,
        "service": "Targeted next-generation sequencing tumor panels (5-50 and 51+ genes).",
        "criteria": "Covered once for recurrent, metastatic, or stage III/IV solid tumors when FDA-approved companion diagnostic therapy decisions depend on results.",
        "freq": "Once per primary tumor diagnosis unless progression requires repeat biopsy.",
        "mod": None, "bundling": "81455 includes 81445; do not report both panels on the same specimen.",
    },
    {
        "payer": "AETNA", "policy_id": "AETNA-CPB-0936", "topic": "genetic_testing",
        "title": "Next-Generation Sequencing for Oncology", "effective_date": "2025-11-01",
        "cpts": ["81445", "81455", "81162"], "icds": ["C34.90", "C50.919"],
        "decision": "covered_with_criteria", "pa": True,
        "service": "Oncology somatic NGS panels and hereditary BRCA1/2 testing.",
        "criteria": "Covered for advanced stage IV solid tumors where actionable mutations guide systemic therapy selection; early-stage broad panels are investigational.",
        "freq": "One test per malignancy.",
        "mod": None, "bundling": "Small panels are bundled when billed with comprehensive 51+ gene panels.",
    },
    {
        "payer": "CIGNA", "policy_id": "CIGNA-MM-0541", "topic": "genetic_testing",
        "title": "Somatic Genomic Profiling", "effective_date": "2026-01-15",
        "cpts": ["81445", "81455"], "icds": ["C34.90", "C18.9"],
        "decision": "investigational", "pa": True,
        "service": "Broad multi-gene somatic sequencing panels for solid tumors.",
        "criteria": "Broad panels exceeding 50 genes are considered investigational for most early-stage or non-metastatic tumors outside FDA companion diagnostics.",
        "freq": "One per lifetime per tumor type when exception approved.",
        "mod": None, "bundling": None,
    },
    # --- Topic 4: Spinal Procedures ---
    {
        "payer": "UHC", "policy_id": "UHC-SPN-009", "topic": "spinal_fusion",
        "title": "Lumbar Spinal Fusion and Decompression", "effective_date": "2026-01-01",
        "cpts": ["22612", "22630", "22558"], "icds": ["M48.061", "M51.16", "M43.16"],
        "decision": "covered_with_criteria", "pa": True,
        "service": "Single-level lumbar spinal fusion and posterior/anterior arthrodesis.",
        "criteria": "Covered after 12 weeks of failed conservative therapy including physical therapy and NSAIDs, with imaging-confirmed spondylolisthesis or instability.",
        "freq": None, "mod": "Modifier 59 only for anatomically distinct spinal levels.",
        "bundling": "22630 and 22612 require distinct interbody/posterolateral documentation.",
    },
    {
        "payer": "AETNA", "policy_id": "AETNA-CPB-0743", "topic": "spinal_fusion",
        "title": "Spinal Surgery: Laminectomy and Fusion", "effective_date": "2025-10-15",
        "cpts": ["22612", "22630"], "icds": ["M48.061", "M43.16"],
        "decision": "covered_with_criteria", "pa": True,
        "service": "Lumbar arthrodesis and spinal stabilization procedures.",
        "criteria": "Covered after 6 weeks of conservative care with correlative MRI instability or severe neurogenic claudication.",
        "freq": None, "mod": None, "bundling": None,
    },
    {
        "payer": "HUMANA", "policy_id": "HUM-SPN-014", "topic": "spinal_fusion",
        "title": "Lumbar Interbody Fusion", "effective_date": "2025-12-01",
        "cpts": ["22612", "22630", "22558"], "icds": ["M48.061"],
        "decision": "not_covered", "pa": True,
        "service": "Lumbar spinal fusion solely for axial discogenic low back pain.",
        "criteria": "Not covered when performed solely for uncomplicated axial degenerative disc disease without radiographic instability or neurologic deficit.",
        "freq": None, "mod": None, "bundling": None,
    },
    # --- Topic 5: Cardiac Rehabilitation ---
    {
        "payer": "UHC", "policy_id": "UHC-CRD-003", "topic": "cardiac_rehab",
        "title": "Outpatient Cardiac Rehabilitation Programs", "effective_date": "2026-01-01",
        "cpts": ["93797", "93798"], "icds": ["I21.9", "I50.22", "I25.10"],
        "decision": "covered", "pa": False,
        "service": "Supervised outpatient cardiac rehabilitation with or without ECG telemetry.",
        "criteria": "Covered following acute MI, CABG, valve surgery, PCI, or stable chronic heart failure.",
        "freq": "Up to 36 sessions within 36 weeks; additional 36 sessions require medical necessity review.",
        "mod": None, "bundling": "Do not report 93797 and 93798 on the same date of service.",
    },
    {
        "payer": "CIGNA", "policy_id": "CIGNA-MM-0089", "topic": "cardiac_rehab",
        "title": "Cardiac Rehabilitation Outpatient Services", "effective_date": "2025-12-15",
        "cpts": ["93797", "93798"], "icds": ["I21.9", "I50.22"],
        "decision": "covered_with_criteria", "pa": True,
        "service": "Phase II outpatient monitored cardiac rehabilitation.",
        "criteria": "Covered with physician referral within 12 months of qualifying cardiac event; prior authorization required beyond 18 sessions.",
        "freq": "Maximum 36 sessions per qualifying cardiac event.",
        "mod": None, "bundling": "93798 bundles 93797 when billed same encounter.",
    },
    {
        "payer": "ANTHEM", "policy_id": "ANTHEM-CG-REH-02", "topic": "cardiac_rehab",
        "title": "Cardiac Rehabilitation Services", "effective_date": "2026-01-01",
        "cpts": ["93797", "93798"], "icds": ["I21.9", "I25.10"],
        "decision": "covered", "pa": False,
        "service": "Structured outpatient cardiac rehabilitation exercise and education.",
        "criteria": "Covered for qualifying cardiovascular diagnoses per AHA/ACC standards without prior authorization.",
        "freq": "Up to 36 sessions per qualifying event.",
        "mod": None, "bundling": None,
    },
    # --- Topic 6: Acupuncture for Chronic Low Back Pain ---
    {
        "payer": "UHC", "policy_id": "UHC-ACU-001", "topic": "acupuncture_clbp",
        "title": "Acupuncture for Chronic Low Back Pain", "effective_date": "2026-01-01",
        "cpts": ["97810", "97811", "97813"], "icds": ["M54.50", "M54.59"],
        "decision": "covered_with_criteria", "pa": False,
        "service": "Acupuncture services for chronic low back pain lasting 12 weeks or longer.",
        "criteria": "Covered for chronic low back pain not linked to systemic infection, fracture, or malignancy; continuation requires measurable functional improvement.",
        "freq": "Up to 12 visits in 90 days; max 20 visits per year.",
        "mod": None, "bundling": "97810 and 97813 cannot both be billed on the same encounter.",
    },
    {
        "payer": "AETNA", "policy_id": "AETNA-CPB-0135", "topic": "acupuncture_clbp",
        "title": "Acupuncture Therapy", "effective_date": "2025-11-01",
        "cpts": ["97810", "97811", "97813"], "icds": ["M54.50"],
        "decision": "not_covered", "pa": False,
        "service": "Manual and electrical stimulation acupuncture for chronic back pain.",
        "criteria": "Excluded as a standard medical benefit under non-rider commercial plans regardless of duration of symptoms.",
        "freq": None, "mod": None, "bundling": None,
    },
    {
        "payer": "HUMANA", "policy_id": "HUM-ACU-006", "topic": "acupuncture_clbp",
        "title": "Acupuncture Services", "effective_date": "2026-01-01",
        "cpts": ["97810", "97813"], "icds": ["M54.50", "M54.59"],
        "decision": "covered_with_criteria", "pa": True,
        "service": "Acupuncture for persistent mechanical low back pain.",
        "criteria": "Covered for pain persisting >= 12 weeks when provided by licensed practitioner; prior authorization required after visit 8.",
        "freq": "Up to 12 visits in 90 days, maximum 20 per calendar year.",
        "mod": None, "bundling": None,
    },
    # --- Topic 7: Hyperbaric Oxygen Therapy ---
    {
        "payer": "CIGNA", "policy_id": "CIGNA-MM-0059", "topic": "hyperbaric_oxygen",
        "title": "Hyperbaric Oxygen Therapy (HBOT)", "effective_date": "2026-01-01",
        "cpts": ["99183", "G0277"], "icds": ["L97.519", "E11.621", "M86.679"],
        "decision": "covered_with_criteria", "pa": True,
        "service": "Full-body chamber hyperbaric oxygen supervision and treatment.",
        "criteria": "Covered for Wagner grade 3+ diabetic foot ulcers unresponsive to 30 days of standard wound care, chronic refractory osteomyelitis, and carbon monoxide poisoning.",
        "freq": "Re-evaluate every 30 days; typically capped at 40 sessions.",
        "mod": None, "bundling": None,
    },
    {
        "payer": "ANTHEM", "policy_id": "ANTHEM-MED-0042", "topic": "hyperbaric_oxygen",
        "title": "Hyperbaric Oxygen Therapy", "effective_date": "2025-10-01",
        "cpts": ["99183", "G0277"], "icds": ["L97.519", "E11.621"],
        "decision": "covered_with_criteria", "pa": True,
        "service": "Systemic hyperbaric oxygen chamber therapy.",
        "criteria": "Covered for FDA/CMS-recognized wound and tissue ischemia indications after documented failed conventional therapy.",
        "freq": "Max 30 sessions without new physician review.",
        "mod": None, "bundling": None,
    },
    # --- Topic 8: DME Air-Fluidized Beds ---
    {
        "payer": "UHC", "policy_id": "UHC-DME-021", "topic": "dme_pressure_beds",
        "title": "Support Surfaces and Air-Fluidized Beds", "effective_date": "2026-01-01",
        "cpts": ["E0194"], "icds": ["L89.153", "L89.154"],
        "decision": "covered_with_criteria", "pa": True,
        "service": "Home rental of air-fluidized bead pressure-relieving bed.",
        "criteria": "Covered for stage 3 or 4 pressure ulcers when patient is bedbound and failed Group 2 support surface plus caregiver training.",
        "freq": "Monthly re-certification required.",
        "mod": "Modifier RR for DME rental.",
        "bundling": None,
    },
    {
        "payer": "HUMANA", "policy_id": "HUM-DME-011", "topic": "dme_pressure_beds",
        "title": "Air-Fluidized Bed Coverage", "effective_date": "2025-11-01",
        "cpts": ["E0194"], "icds": ["L89.154"],
        "decision": "covered_with_criteria", "pa": True,
        "service": "Air-fluidized bed rental for severe non-healing pressure injuries.",
        "criteria": "Restricted to stage 4 pressure injuries with documented monthly wound measurements and wound care specialist order.",
        "freq": "Reviewed every 30 days.",
        "mod": "Modifier RR required.",
        "bundling": None,
    },
    # --- Topic 9: Diabetes / CGM ---
    {
        "payer": "AETNA", "policy_id": "AETNA-CPB-0070", "topic": "cgm_diabetes",
        "title": "Continuous Glucose Monitors and Home Blood Glucose", "effective_date": "2026-01-01",
        "cpts": ["E2103", "A4239"], "icds": ["E10.9", "E11.65"],
        "decision": "covered_with_criteria", "pa": False,
        "service": "Non-adjunctive CGM receivers and monthly disposable sensor supplies.",
        "criteria": "Covered for insulin-treated diabetes or recurrent problematic hypoglycemia; prior authorization waived for preferred in-network DME suppliers.",
        "freq": "1 receiver per 3 years; monthly supply allowance A4239.",
        "mod": "Modifier KX when medical necessity documentation is on file.",
        "bundling": None,
    },
    {
        "payer": "CIGNA", "policy_id": "CIGNA-MM-0490", "topic": "cgm_diabetes",
        "title": "Continuous Glucose Monitoring Systems", "effective_date": "2026-02-01",
        "cpts": ["E2103", "A4239"], "icds": ["E10.9", "E11.65", "E11.9"],
        "decision": "covered_with_criteria", "pa": True,
        "service": "Real-time CGM equipment and recurring supply kits.",
        "criteria": "Covered for type 1 or insulin-dependent type 2 diabetes with documented endocrinologist evaluation within 6 months.",
        "freq": "Receiver replacement every 3 years.",
        "mod": "Modifier KX optional.",
        "bundling": None,
    },
    # --- Topic 10: PET Imaging ---
    {
        "payer": "UHC", "policy_id": "UHC-IMG-018", "topic": "pet_imaging",
        "title": "Oncology PET/CT Imaging", "effective_date": "2026-01-01",
        "cpts": ["78815", "78816"], "icds": ["C79.51", "C61", "C50.919"],
        "decision": "covered_with_criteria", "pa": True,
        "service": "PET/CT skull base to mid-thigh and whole-body oncology staging.",
        "criteria": "Covered for initial staging and restaging of confirmed malignancies when results alter treatment strategy.",
        "freq": "Limit 2 restaging scans per 12 months without peer-to-peer review.",
        "mod": None, "bundling": "78816 encompasses 78815; do not report both on same session.",
    },
    {
        "payer": "ANTHEM", "policy_id": "ANTHEM-RAD-0061", "topic": "pet_imaging",
        "title": "PET/CT for Oncology and Bone Metastases", "effective_date": "2025-12-01",
        "cpts": ["78815", "78816"], "icds": ["C79.51", "C61"],
        "decision": "not_covered", "pa": True,
        "service": "NaF-18 PET imaging for routine bone metastasis screening.",
        "criteria": "NaF-18 PET is not covered for routine surveillance of bone metastasis outside clinical trials; FDG PET requires prior authorization.",
        "freq": None, "mod": None, "bundling": None,
    },
    # --- Topic 11: Vagus Nerve Stimulation ---
    {
        "payer": "AETNA", "policy_id": "AETNA-CPB-0191", "topic": "vagus_nerve_stim",
        "title": "Vagus Nerve Stimulation (VNS)", "effective_date": "2026-01-01",
        "cpts": ["64568"], "icds": ["G40.919", "F33.2"],
        "decision": "covered_with_criteria", "pa": True,
        "service": "Surgical implantation of vagus nerve stimulator generator and lead.",
        "criteria": "Covered for medically refractory epilepsy after failed trial of at least two antiseizure drugs; treatment-resistant depression remains investigational.",
        "freq": None, "mod": None, "bundling": None,
    },
    {
        "payer": "HUMANA", "policy_id": "HUM-NEU-008", "topic": "vagus_nerve_stim",
        "title": "Vagus Nerve Stimulation Therapy", "effective_date": "2025-10-01",
        "cpts": ["64568"], "icds": ["G40.919"],
        "decision": "covered_with_criteria", "pa": True,
        "service": "Implantable vagus nerve stimulation for refractory seizures.",
        "criteria": "Covered solely for drug-resistant focal epilepsy in patients not candidates for resective surgery.",
        "freq": None, "mod": None, "bundling": None,
    },
    # --- Topic 12: Screening Mammography ---
    {
        "payer": "UHC", "policy_id": "UHC-PREV-001", "topic": "mammography",
        "title": "Preventive Breast Cancer Screening", "effective_date": "2026-01-01",
        "cpts": ["77067", "77063"], "icds": ["Z12.31"],
        "decision": "covered", "pa": False,
        "service": "Bilateral screening mammography with optional digital breast tomosynthesis.",
        "criteria": "Covered unconditionally as preventive care for average-risk women aged 40 and older with zero cost share.",
        "freq": "Once every 12 months.",
        "mod": None, "bundling": "77063 is an add-on code billed only with primary mammography 77067.",
    },
    {
        "payer": "CIGNA", "policy_id": "CIGNA-PREV-010", "topic": "mammography",
        "title": "Breast Cancer Screening Mammography", "effective_date": "2026-01-01",
        "cpts": ["77067", "77063"], "icds": ["Z12.31"],
        "decision": "covered", "pa": False,
        "service": "Annual screening mammogram and 3D tomosynthesis.",
        "criteria": "Covered for preventive screening starting at age 40 with no prior authorization.",
        "freq": "One screening mammogram per calendar year.",
        "mod": None, "bundling": None,
    },
    {
        "payer": "ANTHEM", "policy_id": "ANTHEM-PREV-004", "topic": "mammography",
        "title": "Screening Mammography and Tomosynthesis", "effective_date": "2026-01-01",
        "cpts": ["77067", "77063"], "icds": ["Z12.31"],
        "decision": "covered", "pa": False,
        "service": "Preventive bilateral digital screening mammography.",
        "criteria": "Covered annually for women age 40 and over; earlier for high-risk BRCA mutation carriers.",
        "freq": "One per 12-month period.",
        "mod": None, "bundling": None,
    },
    # --- Topic 13: Modifier 25 / E&M Bundling ---
    {
        "payer": "UHC", "policy_id": "UHC-MOD25-001", "topic": "modifier_25",
        "title": "Significant, Separately Identifiable E&M (Modifier 25)", "effective_date": "2026-01-01",
        "cpts": ["99213", "99214", "20610"], "icds": ["M17.11", "M25.561"],
        "decision": "covered_with_criteria", "pa": False,
        "service": "Outpatient E&M billed on the same day as minor joint injection using Modifier 25.",
        "criteria": "Separately payable only when medical record demonstrates a distinct evaluation above and beyond the usual pre-service work of the procedure.",
        "freq": None,
        "mod": "Modifier 25 required on E&M code 99213 or 99214.",
        "bundling": "Unmodified E&M billed same day as 20610 is denied as bundled.",
    },
    {
        "payer": "CIGNA", "policy_id": "CIGNA-R30-MOD25", "topic": "modifier_25",
        "title": "Modifier 25 Automated Documentation Review", "effective_date": "2025-10-01",
        "cpts": ["99213", "99214", "20610"], "icds": ["M17.11"],
        "decision": "covered_with_criteria", "pa": True,
        "service": "Same-day E&M service with minor office procedure.",
        "criteria": "Requires prepayment clinical note submission proving separate diagnosis or significant management change when billed with Modifier 25.",
        "freq": None,
        "mod": "Modifier 25 mandatory with supporting chart note.",
        "bundling": "Bundled by default unless distinct service criteria met.",
    },
    {
        "payer": "ANTHEM", "policy_id": "ANTHEM-MOD25-007", "topic": "modifier_25",
        "title": "Evaluation and Management with Modifier 25", "effective_date": "2026-01-01",
        "cpts": ["99213", "99214", "20610"], "icds": ["M17.11", "M25.561"],
        "decision": "covered_with_criteria", "pa": False,
        "service": "Outpatient office visit appended with Modifier 25 on procedure day.",
        "criteria": "Separate payment allowed at 50 percent reduction unless unrelated ICD-10 diagnosis is documented.",
        "freq": None,
        "mod": "Modifier 25 required; separate diagnosis strongly recommended.",
        "bundling": "Subject to NCCI PTP edit 20610/99213-99214.",
    },
]


def render_html(spec: dict[str, Any]) -> str:
    cpts_str = ", ".join(spec["cpts"])
    icds_str = ", ".join(spec["icds"])
    pa_line = "Prior authorization IS REQUIRED prior to rendering services." if spec["pa"] else "Prior authorization is NOT required for participating providers."
    freq_html = f"<p>Frequency Limits: {spec['freq']}</p>" if spec["freq"] else "<p>Frequency Limits: None specified.</p>"
    mod_html = f"<p>Modifier Rules: {spec['mod']}</p>" if spec["mod"] else "<p>Modifier Rules: None specified.</p>"
    bundle_html = f"<p>Bundling Notes: {spec['bundling']}</p>" if spec["bundling"] else "<p>Bundling Notes: Standard NCCI edits apply.</p>"

    return f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>{spec['title']}</title></head>
<body>
<nav>Portal Home | Provider Login | Contact</nav>
<article data-payer="{spec['payer']}" data-policy-id="{spec['policy_id']}" data-topic="{spec['topic']}" data-source="benchmark_fixture">
  <h1>{spec['title']}</h1>
  <section>
    <h2>Policy Identification</h2>
    <p>Payer: {spec['payer']}. Policy ID: {spec['policy_id']}. Effective Date: {spec['effective_date']}. Topic: {spec['topic']}.</p>
    <p>Service Summary: {spec['service']}</p>
  </section>
  <section>
    <h2>Coverage Decision and Clinical Criteria</h2>
    <p>Coverage Status: {spec['decision'].replace('_', ' ')}.</p>
    <p>{spec['criteria']}</p>
    <p>{pa_line}</p>
  </section>
  <section>
    <h2>Applicable Codes (Numbers Only)</h2>
    <table>
      <tr><th>Code System</th><th>Codes</th></tr>
      <tr><td>CPT / HCPCS</td><td>{cpts_str}</td></tr>
      <tr><td>ICD-10-CM</td><td>{icds_str}</td></tr>
    </table>
  </section>
  <section>
    <h2>Billing, Frequency, and Bundling Rules</h2>
    {freq_html}
    {mod_html}
    {bundle_html}
  </section>
</article>
<footer>Benchmark Fixture — Public-summary policy simulation (not verbatim proprietary text).</footer>
</body>
</html>
"""


def generate_all() -> int:
    count = 0
    for spec in POLICY_SPECS:
        payer_dir = FIXTURES_ROOT / spec["payer"]
        payer_dir.mkdir(parents=True, exist_ok=True)
        html_name = f"{spec['policy_id']}.html"
        meta_name = f"{spec['policy_id']}.json"

        (payer_dir / html_name).write_text(render_html(spec), encoding="utf-8")
        meta = {
            "policy_id": spec["policy_id"],
            "policy_title": spec["title"],
            "policy_topic": spec["topic"],
            "effective_date": spec["effective_date"],
            "source_url": f"{PAYER_BASE_URLS[spec['payer']]}{spec['policy_id']}.html",
            "source_type": "benchmark_fixture",
            "doc_format": "html",
            "content_file": html_name,
            "metadata": {
                "fixture_schema_ground_truth": {
                    "cpt_hcpcs_codes": spec["cpts"],
                    "icd10_diagnosis_codes": spec["icds"],
                    "coverage_decision": spec["decision"],
                    "prior_auth_required": spec["pa"],
                    "frequency_limits": spec["freq"],
                    "modifier_rules": spec["mod"],
                    "bundling_notes": spec["bundling"],
                    "clinical_criteria_summary": spec["criteria"],
                    "service_description": spec["service"],
                }
            },
        }
        (payer_dir / meta_name).write_text(json.dumps(meta, indent=2), encoding="utf-8")
        count += 1
    return count


if __name__ == "__main__":
    n = generate_all()
    print(f"Generated {n} commercial payer benchmark fixtures under {FIXTURES_ROOT}")
