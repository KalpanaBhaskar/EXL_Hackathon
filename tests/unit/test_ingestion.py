"""Unit tests for Phase 3 ingestion layer (allow-list, robots.txt, hashing, version chains)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import yaml

from common.db import RawDocumentORM, get_session_factory
from ingestion.crawlers.cms_crawler import render_ncd_as_policy_html
from ingestion.crawlers.registry import get_crawler
from ingestion.crawlers.uhc_crawler import UHCCrawler
from ingestion.crawlers.live_payer_crawler import extract_effective_date
from ingestion.storage import LocalObjectStore, persist_raw_document


def test_content_hash_dedup_and_version_chaining(tmp_path: Path) -> None:
    sf = get_session_factory(f"sqlite:///{(tmp_path / 'ing.db').as_posix()}")
    store = LocalObjectStore(tmp_path / "raw_store")
    with sf() as session:
        r1 = persist_raw_document(
            session,
            store,
            payer="UHC",
            policy_id="UHC-BAR-001",
            policy_title="Bariatric Surgery",
            policy_topic="bariatric_surgery",
            source_url="https://www.uhcprovider.com/en/policies-protocols/commercial-policies/bariatric",
            source_type="benchmark_fixture",
            doc_format="html",
            raw_bytes=b"<html><body><h1>Coverage v1</h1><p>BMI >= 40</p></body></html>",
            effective_date="2025-01-01",
        )
        assert r1.version_number == 1
        assert r1.skipped_unchanged is False

        # Re-ingesting identical bytes must skip
        r1_dup = persist_raw_document(
            session,
            store,
            payer="UHC",
            policy_id="UHC-BAR-001",
            policy_title="Bariatric Surgery",
            policy_topic="bariatric_surgery",
            source_url="https://www.uhcprovider.com/en/policies-protocols/commercial-policies/bariatric",
            source_type="benchmark_fixture",
            doc_format="html",
            raw_bytes=b"<html><body><h1>Coverage v1</h1><p>BMI >= 40</p></body></html>",
            effective_date="2025-01-01",
        )
        assert r1_dup.skipped_unchanged is True
        assert r1_dup.doc_id == r1.doc_id

        # Changed content creates v2 and supersedes v1
        r2 = persist_raw_document(
            session,
            store,
            payer="UHC",
            policy_id="UHC-BAR-001",
            policy_title="Bariatric Surgery",
            policy_topic="bariatric_surgery",
            source_url="https://www.uhcprovider.com/en/policies-protocols/commercial-policies/bariatric",
            source_type="benchmark_fixture",
            doc_format="html",
            raw_bytes=b"<html><body><h1>Coverage v2</h1><p>BMI >= 35</p></body></html>",
            effective_date="2026-01-01",
        )
        assert r2.version_number == 2
        assert r2.is_new_version is True
        assert r2.superseded_doc_id == r1.doc_id

        v1 = session.get(RawDocumentORM, r1.doc_id)
        v2 = session.get(RawDocumentORM, r2.doc_id)
        assert v1.is_current is False
        assert v1.superseded_by == r2.doc_id
        assert v2.is_current is True
        assert store.get_bytes(v2.storage_path).startswith(b"<html>")


def test_robots_txt_and_allowed_paths(tmp_path: Path) -> None:
    crawler = UHCCrawler(object_store=LocalObjectStore(tmp_path))
    robots = "User-agent: *\nDisallow: /en/policies-protocols/commercial-policies/private/\nAllow: /en/policies-protocols/commercial-policies/\n"
    assert (
        crawler.is_url_allowed(
            "https://www.uhcprovider.com/en/policies-protocols/commercial-policies/bariatric.pdf",
            robots_txt_content=robots,
        )
        is True
    )
    assert (
        crawler.is_url_allowed(
            "https://www.uhcprovider.com/en/policies-protocols/commercial-policies/private/secret.pdf",
            robots_txt_content=robots,
        )
        is False
    )
    assert (
        crawler.is_url_allowed(
            "https://www.uhcprovider.com/admin/internal",
            robots_txt_content=robots,
        )
        is False
    )


def test_render_ncd_html_and_registry() -> None:
    html = render_ncd_as_policy_html(
        {
            "document_display_id": "100.1",
            "title": "Bariatric Surgery",
            "effective_date": "09/24/2024",
            "item_service_description": "<p>Roux-en-Y bypass</p>",
            "indications_limitations": "<p>BMI >= 35 with comorbidity</p>",
            "reasons_for_denial": "<p>Does not meet criteria</p>",
        },
        topic="bariatric_surgery",
    )
    assert b"NCD_100.1" in html
    assert b"2024-09-24" in html
    assert b"BMI >= 35" in html
    assert get_crawler("CMS_MEDICARE").payer_code == "CMS_MEDICARE"
    assert get_crawler("CIGNA").payer_code == "CIGNA"


def test_controlled_live_payer_crawl_preserves_fixture_behavior(tmp_path: Path) -> None:
    cfg_file = tmp_path / "allowed_sources.yaml"
    cfg_file.write_text(
        yaml.safe_dump(
            {
                "defaults": {
                    "respect_robots_txt": True,
                    "user_agent": "TestPolicyBot/1.0",
                },
                "sources": {
                    "UHC": {
                        "display_name": "UHC Live Pilot",
                        "mode": "benchmark_fixture_plus_live_pilot",
                        "base_url": "https://www.uhcprovider.com",
                        "robots_url": "https://www.uhcprovider.com/robots.txt",
                        "delay_seconds": 1.0,
                        "allowed_paths": ["/content/dam/provider/docs/public/policies/"],
                        "live_urls": [
                            {
                                "policy_id": "UHC-LIVE-BAR-TEST",
                                "title": "Bariatric Surgery Live Pilot",
                                "topic": "bariatric_surgery",
                                "doc_format": "html",
                                "url": "https://www.uhcprovider.com/content/dam/provider/docs/public/policies/bariatric.html",
                            }
                        ],
                    }
                },
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    sf = get_session_factory(f"sqlite:///{(tmp_path / 'live.db').as_posix()}")
    store = LocalObjectStore(tmp_path / "raw")
    crawler = UHCCrawler(
        allowlist_path=cfg_file,
        object_store=store,
    )
    html = b"<html><body><h1>Bariatric Surgery</h1><p>Effective Date: 01.01.2026</p></body></html>"

    with sf() as session:
        with patch(
            "ingestion.crawlers.payer_fixture_crawler.CommercialPayerCrawler.crawl",
            return_value=[],
        ), patch.object(crawler, "fetch_url", return_value=html):
            results = crawler.crawl(session)

    assert len(results) == 1
    assert results[0].skipped_unchanged is False
    assert results[0].version_number == 1

    with sf() as session:
        doc = session.query(RawDocumentORM).filter_by(policy_id="UHC-LIVE-BAR-TEST").one()
        assert doc.source_type == "live_payer_web"
        assert doc.source_url.endswith("/bariatric.html")
        assert doc.effective_date == "2026-01-01"
        assert doc.metadata_json["is_real_live_source"] is True
        assert doc.metadata_json["live_pilot"] is True


def test_effective_date_parser_supports_public_policy_formats() -> None:
    assert extract_effective_date(
        b"<html><body><p>Effective Date: 12/01/2025</p></body></html>",
        "html",
    ) == "2025-12-01"
    assert extract_effective_date(
        b"<html><body><p>Effective Date: January 15, 2026</p></body></html>",
        "html",
    ) == "2026-01-15"
    assert extract_effective_date(
        b"<html><body><p>Effective 12/01/2026</p></body></html>",
        "html",
    ) == "2026-12-01"
