"""HCPCS Level II & CPT-number-only reference loader.

Compliance guardrail (Section 16):
  - AMA CPT long descriptions are proprietary and NEVER stored here.
  - Only code numbers, topic tags, and short paraphrased internal labels are persisted.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from common.config import get_settings
from common.db import RefHCPCSCodeORM, get_session_factory
from common.logging_utils import get_logger

logger = get_logger(__name__)

# Curated code-number-only crosswalk entries for our 12 benchmark topics.
# Zero verbatim AMA CPT descriptions are stored.
CORE_PROCEDURE_CODES: list[dict] = [
    # Bariatric surgery
    {"code": "43644", "code_system": "CPT_NUMBER_ONLY", "topic": "bariatric_surgery", "paraphrased_label": "Laparoscopic gastric bypass (Roux-en-Y)", "is_licensed_ama": True},
    {"code": "43645", "code_system": "CPT_NUMBER_ONLY", "topic": "bariatric_surgery", "paraphrased_label": "Laparoscopic gastric bypass, extended", "is_licensed_ama": True},
    {"code": "43775", "code_system": "CPT_NUMBER_ONLY", "topic": "bariatric_surgery", "paraphrased_label": "Laparoscopic sleeve gastrectomy", "is_licensed_ama": True},
    {"code": "43770", "code_system": "CPT_NUMBER_ONLY", "topic": "bariatric_surgery", "paraphrased_label": "Laparoscopic adjustable gastric band placement", "is_licensed_ama": True},
    # Sleep studies
    {"code": "95810", "code_system": "CPT_NUMBER_ONLY", "topic": "sleep_studies", "paraphrased_label": "In-lab diagnostic polysomnography", "is_licensed_ama": True},
    {"code": "95811", "code_system": "CPT_NUMBER_ONLY", "topic": "sleep_studies", "paraphrased_label": "In-lab sleep study with PAP titration", "is_licensed_ama": True},
    {"code": "95806", "code_system": "CPT_NUMBER_ONLY", "topic": "sleep_studies", "paraphrased_label": "Home sleep apnea test (unattended)", "is_licensed_ama": True},
    {"code": "G0399", "code_system": "HCPCS_II", "topic": "sleep_studies", "paraphrased_label": "Home sleep test Type III device", "is_licensed_ama": False},
    {"code": "E0601", "code_system": "HCPCS_II", "topic": "sleep_studies", "paraphrased_label": "Continuous positive airway pressure device", "is_licensed_ama": False},
    # Genetic testing / NGS
    {"code": "81445", "code_system": "CPT_NUMBER_ONLY", "topic": "genetic_testing", "paraphrased_label": "Solid tumor genomic panel (5-50 genes)", "is_licensed_ama": True},
    {"code": "81455", "code_system": "CPT_NUMBER_ONLY", "topic": "genetic_testing", "paraphrased_label": "Solid/hematologic tumor panel (51+ genes)", "is_licensed_ama": True},
    {"code": "81162", "code_system": "CPT_NUMBER_ONLY", "topic": "genetic_testing", "paraphrased_label": "BRCA1/2 full sequence and duplication panel", "is_licensed_ama": True},
    # Spinal fusion
    {"code": "22612", "code_system": "CPT_NUMBER_ONLY", "topic": "spinal_fusion", "paraphrased_label": "Lumbar posterior arthrodesis, single level", "is_licensed_ama": True},
    {"code": "22630", "code_system": "CPT_NUMBER_ONLY", "topic": "spinal_fusion", "paraphrased_label": "Lumbar interbody arthrodesis, posterior", "is_licensed_ama": True},
    {"code": "22558", "code_system": "CPT_NUMBER_ONLY", "topic": "spinal_fusion", "paraphrased_label": "Lumbar anterior interbody fusion", "is_licensed_ama": True},
    # Cardiac rehab
    {"code": "93797", "code_system": "CPT_NUMBER_ONLY", "topic": "cardiac_rehab", "paraphrased_label": "Outpatient cardiac rehab, without ECG monitoring", "is_licensed_ama": True},
    {"code": "93798", "code_system": "CPT_NUMBER_ONLY", "topic": "cardiac_rehab", "paraphrased_label": "Outpatient cardiac rehab, with ECG monitoring", "is_licensed_ama": True},
    # Acupuncture for cLBP
    {"code": "97810", "code_system": "CPT_NUMBER_ONLY", "topic": "acupuncture_clbp", "paraphrased_label": "Acupuncture initial 15 min without stimulation", "is_licensed_ama": True},
    {"code": "97811", "code_system": "CPT_NUMBER_ONLY", "topic": "acupuncture_clbp", "paraphrased_label": "Acupuncture each additional 15 min", "is_licensed_ama": True},
    {"code": "97813", "code_system": "CPT_NUMBER_ONLY", "topic": "acupuncture_clbp", "paraphrased_label": "Acupuncture initial 15 min with stimulation", "is_licensed_ama": True},
    # Modifier 25 / E&M bundling
    {"code": "99213", "code_system": "CPT_NUMBER_ONLY", "topic": "modifier_25", "paraphrased_label": "Established outpatient E&M level 3", "is_licensed_ama": True},
    {"code": "99214", "code_system": "CPT_NUMBER_ONLY", "topic": "modifier_25", "paraphrased_label": "Established outpatient E&M level 4", "is_licensed_ama": True},
    {"code": "20610", "code_system": "CPT_NUMBER_ONLY", "topic": "modifier_25", "paraphrased_label": "Major joint arthrocentesis/injection", "is_licensed_ama": True},
    # Hyperbaric oxygen therapy
    {"code": "99183", "code_system": "CPT_NUMBER_ONLY", "topic": "hyperbaric_oxygen", "paraphrased_label": "Hyperbaric oxygen supervision per session", "is_licensed_ama": True},
    {"code": "G0277", "code_system": "HCPCS_II", "topic": "hyperbaric_oxygen", "paraphrased_label": "Hyperbaric oxygen chamber full body per 30 min", "is_licensed_ama": False},
    # DME / Air-fluidized beds & CGM
    {"code": "E0194", "code_system": "HCPCS_II", "topic": "dme_pressure_beds", "paraphrased_label": "Air-fluidized bed rental", "is_licensed_ama": False},
    {"code": "E2103", "code_system": "HCPCS_II", "topic": "cgm_diabetes", "paraphrased_label": "Non-adjunctive CGM receiver", "is_licensed_ama": False},
    {"code": "A4239", "code_system": "HCPCS_II", "topic": "cgm_diabetes", "paraphrased_label": "CGM supply allowance per month", "is_licensed_ama": False},
    # PET Imaging
    {"code": "78815", "code_system": "CPT_NUMBER_ONLY", "topic": "pet_imaging", "paraphrased_label": "PET/CT skull base to mid-thigh", "is_licensed_ama": True},
    {"code": "78816", "code_system": "CPT_NUMBER_ONLY", "topic": "pet_imaging", "paraphrased_label": "PET/CT whole body imaging", "is_licensed_ama": True},
    # Vagus nerve stimulation
    {"code": "64568", "code_system": "CPT_NUMBER_ONLY", "topic": "vagus_nerve_stim", "paraphrased_label": "Vagus nerve pulse generator and lead implant", "is_licensed_ama": True},
    # Screening mammography
    {"code": "77067", "code_system": "CPT_NUMBER_ONLY", "topic": "mammography", "paraphrased_label": "Bilateral screening mammography", "is_licensed_ama": True},
    {"code": "77063", "code_system": "CPT_NUMBER_ONLY", "topic": "mammography", "paraphrased_label": "Screening digital breast tomosynthesis add-on", "is_licensed_ama": True},
]


def load_hcpcs_reference(session: Session, entries: list[dict] | None = None) -> int:
    rows = entries if entries is not None else CORE_PROCEDURE_CODES
    count = 0
    for item in rows:
        existing = session.get(RefHCPCSCodeORM, item["code"])
        if existing is None:
            session.add(RefHCPCSCodeORM(**item))
        else:
            existing.topic = item["topic"]
            existing.paraphrased_label = item["paraphrased_label"]
            existing.code_system = item["code_system"]
            existing.is_licensed_ama = bool(item["is_licensed_ama"])
        count += 1
    session.commit()
    logger.info("Loaded HCPCS/CPT-number reference", extra={"stage": "ref_hcpcs", "extra_data": {"rows_loaded": count}})
    return count


def run_load_hcpcs() -> int:
    settings = get_settings()
    session_factory = get_session_factory(settings.database_url)
    with session_factory() as session:
        return load_hcpcs_reference(session)


if __name__ == "__main__":
    print(f"Loaded {run_load_hcpcs()} HCPCS/CPT-number reference records.")
