"""Loader for CDC/NCHS FY2026 ICD-10-CM public-domain diagnosis codes.

Source: https://ftp.cdc.gov/pub/Health_Statistics/NCHS/Publications/ICD10CM/2026/
Specifically: icd10cm-Code%20Descriptions-2026.zip (order file + codes file).
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from typing import Iterable

import httpx
from sqlalchemy.orm import Session

from common.config import get_settings
from common.db import RefICD10CMORM, get_session_factory
from common.logging_utils import get_logger

logger = get_logger(__name__)

CDC_ICD10_2026_DIR = "https://ftp.cdc.gov/pub/Health_Statistics/NCHS/Publications/ICD10CM/2026/"
ICD10_CODE_DESC_ZIP_URL = f"{CDC_ICD10_2026_DIR}icd10cm-Code%20Descriptions-2026.zip"
DEFAULT_ZIP_FILENAME = "icd10cm-Code-Descriptions-2026.zip"


def format_icd10_with_dot(code_nodot: str) -> str:
    """Convert raw ICD-10-CM code (e.g. 'E6601') to dotted form ('E66.01')."""
    clean = code_nodot.strip().upper().replace(".", "")
    if len(clean) <= 3:
        return clean
    return f"{clean[:3]}.{clean[3:]}"


def download_icd10_2026_zip(
    dest_dir: Path | None = None,
    url: str = ICD10_CODE_DESC_ZIP_URL,
    force: bool = False,
    timeout: int = 60,
) -> Path:
    """Download the official CDC FY2026 ICD-10-CM code descriptions ZIP (cached locally)."""
    settings = get_settings()
    target_dir = dest_dir or settings.downloads_dir
    target_dir.mkdir(parents=True, exist_ok=True)
    zip_path = target_dir / DEFAULT_ZIP_FILENAME

    if zip_path.exists() and zip_path.stat().st_size > 100_000 and not force:
        logger.info("Using cached ICD-10-CM FY2026 ZIP", extra={"stage": "ref_icd10", "extra_data": {"path": str(zip_path)}})
        return zip_path

    headers = {"User-Agent": settings.crawler_user_agent}
    logger.info("Downloading ICD-10-CM FY2026 ZIP", extra={"stage": "ref_icd10", "extra_data": {"url": url}})
    with httpx.Client(timeout=timeout, follow_redirects=True, headers=headers) as client:
        resp = client.get(url)
        resp.raise_for_status()
        zip_path.write_bytes(resp.content)

    logger.info(
        "Downloaded ICD-10-CM FY2026 ZIP",
        extra={"stage": "ref_icd10", "extra_data": {"bytes": zip_path.stat().st_size, "path": str(zip_path)}},
    )
    return zip_path


def parse_order_line(line: str) -> dict | None:
    """Parse one line from CDC icd10cm-order-2026.txt fixed-width format.

    Layout (official CMS/NCHS spec):
      cols 0-4   : 5-digit order number
      cols 6-12  : 7-char ICD-10-CM code without dot (space-padded)
      col  14    : 0 = header/non-billable, 1 = valid billable code
      cols 16-75 : short description (60 chars)
      cols 77+   : long description
    """
    if len(line) < 17:
        return None
    order_str = line[0:5].strip()
    if not order_str.isdigit():
        return None
    code_nodot = line[6:13].strip().upper()
    if not code_nodot:
        return None
    billable_flag = line[14:15].strip()
    is_billable = billable_flag == "1"
    short_desc = line[16:76].strip()
    long_desc = line[77:].strip() or short_desc
    code = format_icd10_with_dot(code_nodot)
    return {
        "code": code,
        "code_nodot": code_nodot,
        "short_desc": short_desc[:256],
        "long_desc": long_desc,
        "chapter_prefix": code[0],
        "fiscal_year": 2026,
        "is_billable": is_billable,
        "source_url": ICD10_CODE_DESC_ZIP_URL,
    }


def parse_simple_code_line(line: str) -> dict | None:
    """Fallback parser for icd10cm-codes-2026.txt ('CODE   Description')."""
    stripped = line.strip()
    if not stripped:
        return None
    match = re.match(r"^([A-TV-Z][0-9][0-9AB][0-9A-TV-Z]{0,4})\s+(.+)$", stripped, re.IGNORECASE)
    if not match:
        return None
    code_nodot = match.group(1).upper()
    desc = match.group(2).strip()
    code = format_icd10_with_dot(code_nodot)
    return {
        "code": code,
        "code_nodot": code_nodot,
        "short_desc": desc[:256],
        "long_desc": desc,
        "chapter_prefix": code[0],
        "fiscal_year": 2026,
        "is_billable": True,
        "source_url": ICD10_CODE_DESC_ZIP_URL,
    }


def iter_icd10_rows_from_zip(zip_path: Path) -> Iterable[dict]:
    """Yield parsed FY2026 ICD-10-CM rows from the downloaded CDC ZIP archive."""
    with zipfile.ZipFile(zip_path, "r") as zf:
        names = zf.namelist()
        # Prefer the order file because it includes billable vs header status and short + long descriptions
        order_candidates = [n for n in names if "order" in n.lower() and n.lower().endswith(".txt")]
        code_candidates = [n for n in names if "codes" in n.lower() and "addenda" not in n.lower() and n.lower().endswith(".txt")]

        if order_candidates:
            target = sorted(order_candidates)[0]
            parser = parse_order_line
        elif code_candidates:
            target = sorted(code_candidates)[0]
            parser = parse_simple_code_line
        else:
            raise ValueError(f"No ICD-10-CM codes/order .txt file found inside {zip_path}: {names}")

        logger.info("Parsing ICD-10-CM file from ZIP", extra={"stage": "ref_icd10", "extra_data": {"member": target}})
        with zf.open(target, "r") as fh:
            for raw_line in fh:
                row = parser(raw_line.decode("utf-8", errors="replace").rstrip("\r\n"))
                if row is not None:
                    yield row


def load_icd10_into_db(
    session: Session,
    rows: Iterable[dict],
    batch_size: int = 5000,
    replace_existing: bool = True,
) -> int:
    """Bulk-load ICD-10-CM FY2026 rows into ref_icd10cm."""
    if replace_existing:
        session.query(RefICD10CMORM).filter(RefICD10CMORM.fiscal_year == 2026).delete()
        session.commit()

    batch: list[dict] = []
    seen_codes: set[str] = set()
    total = 0

    for row in rows:
        code = row["code"]
        if code in seen_codes:
            continue
        seen_codes.add(code)
        batch.append(row)
        if len(batch) >= batch_size:
            session.bulk_insert_mappings(RefICD10CMORM, batch)
            session.commit()
            total += len(batch)
            batch.clear()

    if batch:
        session.bulk_insert_mappings(RefICD10CMORM, batch)
        session.commit()
        total += len(batch)

    logger.info("Loaded ICD-10-CM FY2026 into DB", extra={"stage": "ref_icd10", "extra_data": {"rows_loaded": total}})
    return total


def validate_icd10_codes(session: Session, codes: Iterable[str]) -> dict[str, dict]:
    """Validate extracted ICD-10-CM codes against the loaded FY2026 reference table."""
    normalized = [c.strip().upper() for c in codes if c and c.strip()]
    if not normalized:
        return {}
    nodot_map = {c.replace(".", ""): c for c in normalized}
    found = (
        session.query(RefICD10CMORM)
        .filter(RefICD10CMORM.code_nodot.in_(list(nodot_map.keys())))
        .all()
    )
    by_nodot = {row.code_nodot: row for row in found}
    result: dict[str, dict] = {}
    for code in normalized:
        rec = by_nodot.get(code.replace(".", ""))
        if rec:
            result[code] = {
                "valid_fy2026": True,
                "is_billable": bool(rec.is_billable),
                "short_desc": rec.short_desc,
                "canonical_code": rec.code,
            }
        else:
            result[code] = {
                "valid_fy2026": False,
                "is_billable": False,
                "short_desc": None,
                "canonical_code": code,
            }
    return result


def run_load_icd10(force_download: bool = False) -> int:
    settings = get_settings()
    zip_path = download_icd10_2026_zip(force=force_download)
    session_factory = get_session_factory(settings.database_url)
    with session_factory() as session:
        return load_icd10_into_db(session, iter_icd10_rows_from_zip(zip_path))


if __name__ == "__main__":
    count = run_load_icd10()
    print(f"Loaded {count:,} FY2026 ICD-10-CM codes.")
