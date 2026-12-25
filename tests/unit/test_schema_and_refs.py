"""Unit tests for Phase 1 (schema & domain models) and Phase 2 (reference loaders)."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import jsonschema
import pytest

from common.db import RefCMSPolicyORM, RefHCPCSCodeORM, RefICD10CMORM, RefNCCIEditORM, get_session_factory
from common.hashing import normalized_text_hash, sha256_text
from common.models import CoverageDecision, ExtractedPolicyRecord, SourceCitation, validate_against_schema
from normalization.reference_data.load_hcpcs import load_hcpcs_reference
from normalization.reference_data.load_icd10 import (
    format_icd10_with_dot,
    iter_icd10_rows_from_zip,
    load_icd10_into_db,
    parse_order_line,
    validate_icd10_codes,
)
from normalization.reference_data.load_ncci import load_ncci_edits
from normalization.reference_data.load_ncd_lcd import strip_html_tags, upsert_cms_lcd_list, upsert_cms_ncd_list


def _make_valid_record() -> ExtractedPolicyRecord:
    return ExtractedPolicyRecord(
        record_id="rec-001",
        payer="CMS_MEDICARE",
        policy_id="NCD_100.1",
        policy_title="Bariatric Surgery for Treatment of Co-Morbid Conditions Related to Morbid Obesity",
        policy_topic="bariatric_surgery",
        effective_date="2024-09-24",
        version_hash=sha256_text("sample doc content"),
        superseded_by=None,
        service_description="Surgical weight reduction procedures including laparoscopic gastric bypass.",
        cpt_hcpcs_codes=["43775", "43644"],
        icd10_diagnosis_codes=["E66.01", "Z68.41"],
        coverage_decision=CoverageDecision.COVERED_WITH_CRITERIA,
        clinical_criteria_summary="Covered when BMI >= 35 with at least one obesity-related comorbidity and failed medical management.",
        prior_auth_required=False,
        frequency_limits="One primary procedure per lifetime unless complication revision required.",
        modifier_rules=None,
        bundling_notes=None,
        source=SourceCitation(
            doc_id="doc-100-1",
            section_heading="Indications and Limitations of Coverage",
            page_number=1,
            char_offset_start=120,
            char_offset_end=840,
            excerpt_hash=sha256_text("excerpt"),
        ),
        extraction_confidence=0.93,
        hallucination_check_passed=True,
        needs_human_review=False,
        reviewed_by=None,
        reviewed_at=None,
    )


def test_schema_validation_passes_and_sorts_codes() -> None:
    rec = _make_valid_record()
    assert rec.cpt_hcpcs_codes == ["43644", "43775"]
    validate_against_schema(rec)


def test_schema_rejects_missing_source_or_bad_hash() -> None:
    raw = _make_valid_record().model_dump(mode="json")
    raw["source"]["excerpt_hash"] = "not-a-sha256"
    with pytest.raises(jsonschema.ValidationError):
        validate_against_schema(raw)

    del raw["source"]
    with pytest.raises(jsonschema.ValidationError):
        validate_against_schema(raw)


def test_source_citation_rejects_reversed_offsets() -> None:
    with pytest.raises(ValueError):
        SourceCitation(
            doc_id="d1",
            section_heading="Coverage",
            page_number=1,
            char_offset_start=500,
            char_offset_end=100,
            excerpt_hash=sha256_text("x"),
        )


def test_normalized_text_hash_ignores_whitespace() -> None:
    assert normalized_text_hash("hello   world\n\tfoo") == normalized_text_hash("hello world foo")


def test_icd10_order_line_parser_and_zip_loader(tmp_path: Path) -> None:
    assert format_icd10_with_dot("E6601") == "E66.01"
    assert format_icd10_with_dot("E66") == "E66"

    # Fixed-width order line matching NCHS spec
    # cols 0-4 order, col 5 space, cols 6-12 code, col 13 space, col 14 flag, col 15 space, cols 16-75 short, 77+ long
    line_hdr = f"{'00001':5s} {'E66':7s} 0 {'Overweight and obesity':60s} Overweight and obesity header"
    line_leaf = f"{'00002':5s} {'E6601':7s} 1 {'Morbid (severe) obesity due to excess calories':60s} Morbid (severe) obesity due to excess calories"
    parsed_leaf = parse_order_line(line_leaf)
    assert parsed_leaf is not None
    assert parsed_leaf["code"] == "E66.01"
    assert parsed_leaf["is_billable"] is True

    parsed_hdr = parse_order_line(line_hdr)
    assert parsed_hdr is not None
    assert parsed_hdr["is_billable"] is False

    zip_file = tmp_path / "icd10_test.zip"
    with zipfile.ZipFile(zip_file, "w") as zf:
        zf.writestr("icd10cm-order-2026.txt", "\n".join([line_hdr, line_leaf]))

    sf = get_session_factory(f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    with sf() as session:
        rows = list(iter_icd10_rows_from_zip(zip_file))
        loaded = load_icd10_into_db(session, rows)
        assert loaded == 2
        assert session.query(RefICD10CMORM).count() == 2

        check = validate_icd10_codes(session, ["E66.01", "E66", "Z99.99"])
        assert check["E66.01"]["valid_fy2026"] is True
        assert check["E66.01"]["is_billable"] is True
        assert check["E66"]["valid_fy2026"] is True
        assert check["E66"]["is_billable"] is False
        assert check["Z99.99"]["valid_fy2026"] is False


def test_cms_hcpcs_ncci_loaders(tmp_path: Path) -> None:
    sf = get_session_factory(f"sqlite:///{(tmp_path / 'cms.db').as_posix()}")
    with sf() as session:
        ncd_count = upsert_cms_ncd_list(
            session,
            [
                {
                    "document_id": 100,
                    "document_version": 3,
                    "document_display_id": "100.1",
                    "title": "Bariatric Surgery",
                    "chapter": "100",
                    "last_updated": "09/24/2024",
                    "url": "/data/ncd?ncdid=100&ncdver=3",
                }
            ],
        )
        lcd_count = upsert_cms_lcd_list(
            session,
            [
                {
                    "document_id": 35026,
                    "document_version": 2,
                    "document_display_id": "L35026",
                    "title": "Bariatric Surgical Management",
                    "contractor_name_type": "CGS Administrators",
                    "updated_on": "10/01/2025",
                    "effective_date": "10/01/2025",
                    "url": "/data/lcd?lcdid=35026&lcdver=2",
                }
            ],
        )
        assert ncd_count == 1
        assert lcd_count == 1
        assert session.query(RefCMSPolicyORM).count() == 2

        assert load_hcpcs_reference(session) >= 25
        assert session.query(RefHCPCSCodeORM).count() >= 25

        assert load_ncci_edits(session) >= 10
        assert session.query(RefNCCIEditORM).count() >= 10

    assert strip_html_tags("<p>Hello&nbsp;<b>World</b></p>") == "Hello World"
