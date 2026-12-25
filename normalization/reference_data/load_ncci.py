"""CMS NCCI Procedure-to-Procedure (PTP) bundling edit loader.

Includes curated benchmark edits aligned to our payment-integrity topics plus
a TSV/CSV loader for full quarterly CMS NCCI Practitioner PTP files.
"""

from __future__ import annotations

import csv
from pathlib import Path

from sqlalchemy.orm import Session

from common.config import get_settings
from common.db import RefNCCIEditORM, get_session_factory
from common.logging_utils import get_logger

logger = get_logger(__name__)

# Representative public CMS NCCI PTP bundling pairs relevant to benchmark topics.
CORE_NCCI_EDITS: list[dict] = [
    {
        "column1_code": "20610",
        "column2_code": "99213",
        "modifier_indicator": "1",
        "effective_date": "2025-01-01",
        "rationale": "E&M separately payable only with modifier 25 for distinct service",
    },
    {
        "column1_code": "20610",
        "column2_code": "99214",
        "modifier_indicator": "1",
        "effective_date": "2025-01-01",
        "rationale": "E&M separately payable only with modifier 25 for distinct service",
    },
    {
        "column1_code": "43644",
        "column2_code": "43775",
        "modifier_indicator": "0",
        "effective_date": "2024-01-01",
        "rationale": "Mutually exclusive bariatric procedures on same encounter",
    },
    {
        "column1_code": "95811",
        "column2_code": "95810",
        "modifier_indicator": "0",
        "effective_date": "2024-01-01",
        "rationale": "Split-night/titration study bundles diagnostic polysomnography",
    },
    {
        "column1_code": "95810",
        "column2_code": "95806",
        "modifier_indicator": "1",
        "effective_date": "2024-01-01",
        "rationale": "In-lab PSG and HSAT not typically billed same day without distinct indication",
    },
    {
        "column1_code": "81455",
        "column2_code": "81445",
        "modifier_indicator": "0",
        "effective_date": "2024-07-01",
        "rationale": "Comprehensive 51+ gene NGS panel includes smaller solid tumor panel",
    },
    {
        "column1_code": "93798",
        "column2_code": "93797",
        "modifier_indicator": "0",
        "effective_date": "2024-01-01",
        "rationale": "Monitored and unmonitored cardiac rehab cannot both be billed same session",
    },
    {
        "column1_code": "78816",
        "column2_code": "78815",
        "modifier_indicator": "0",
        "effective_date": "2024-01-01",
        "rationale": "Whole-body PET/CT encompasses skull-base-to-mid-thigh PET/CT",
    },
    {
        "column1_code": "22630",
        "column2_code": "22612",
        "modifier_indicator": "1",
        "effective_date": "2024-01-01",
        "rationale": "Posterior interbody and posterolateral fusion require distinct documentation/modifier",
    },
    {
        "column1_code": "97813",
        "column2_code": "97810",
        "modifier_indicator": "0",
        "effective_date": "2024-01-01",
        "rationale": "Initial acupuncture code billed once per encounter (with or without e-stim)",
    },
]


def load_ncci_edits(session: Session, entries: list[dict] | None = None) -> int:
    rows = entries if entries is not None else CORE_NCCI_EDITS
    count = 0
    for item in rows:
        existing = (
            session.query(RefNCCIEditORM)
            .filter_by(column1_code=item["column1_code"], column2_code=item["column2_code"])
            .one_or_none()
        )
        if existing is None:
            session.add(RefNCCIEditORM(**item))
        else:
            existing.modifier_indicator = item["modifier_indicator"]
            existing.effective_date = item["effective_date"]
            existing.rationale = item["rationale"]
        count += 1
    session.commit()
    logger.info("Loaded NCCI PTP edits", extra={"stage": "ref_ncci", "extra_data": {"rows_loaded": count}})
    return count


def load_ncci_from_file(session: Session, file_path: Path, delimiter: str = "\t") -> int:
    """Load an official CMS NCCI PTP Practitioner file (TSV/CSV)."""
    entries: list[dict] = []
    with file_path.open("r", encoding="utf-8", errors="replace") as fh:
        reader = csv.DictReader(fh, delimiter=delimiter)
        for row in reader:
            c1 = (row.get("Column 1") or row.get("column1_code") or "").strip().upper()
            c2 = (row.get("Column 2") or row.get("column2_code") or "").strip().upper()
            if not c1 or not c2:
                continue
            entries.append(
                {
                    "column1_code": c1,
                    "column2_code": c2,
                    "modifier_indicator": (row.get("Modifier") or row.get("modifier_indicator") or "9").strip(),
                    "effective_date": (row.get("Effective Date") or row.get("effective_date") or "2026-01-01").strip()[:10],
                    "rationale": (row.get("PTP Edit Rationale") or row.get("rationale") or "CMS NCCI PTP edit").strip()[:256],
                }
            )
    return load_ncci_edits(session, entries)


def run_load_ncci() -> int:
    settings = get_settings()
    session_factory = get_session_factory(settings.database_url)
    with session_factory() as session:
        return load_ncci_edits(session)


if __name__ == "__main__":
    print(f"Loaded {run_load_ncci()} NCCI PTP edits.")
