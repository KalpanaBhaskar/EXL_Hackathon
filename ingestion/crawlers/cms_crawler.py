"""Live CMS Medicare Coverage Database crawler using https://api.coverage.cms.gov/."""

from __future__ import annotations

import json
import re
from typing import Any

from sqlalchemy.orm import Session

from common.db import RefCMSPolicyORM
from common.logging_utils import get_logger
from ingestion.crawlers.base_crawler import BaseCrawler
from ingestion.storage import StoreResult
from normalization.reference_data.load_ncd_lcd import (
    CMS_API_BASE,
    CMSCoverageAPIClient,
    strip_html_tags,
    upsert_cms_ncd_list,
)

logger = get_logger(__name__)


def _normalize_date_to_iso(raw: str | None) -> str | None:
    if not raw:
        return None
    s = raw.strip()
    m_iso = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
    if m_iso:
        return f"{m_iso.group(1)}-{m_iso.group(2)}-{m_iso.group(3)}"
    m_us = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})", s)
    if m_us:
        return f"{m_us.group(3)}-{int(m_us.group(1)):02d}-{int(m_us.group(2)):02d}"
    return None


def render_ncd_as_policy_html(detail: dict[str, Any], topic: str) -> bytes:
    """Render official CMS NCD JSON detail into clean structured HTML for uniform parsing."""
    display_id = detail.get("document_display_id") or detail.get("document_id")
    title = detail.get("title") or f"NCD {display_id}"
    eff_date = _normalize_date_to_iso(detail.get("effective_date")) or "unknown"
    benefit = strip_html_tags(detail.get("benefit_category"))
    service_desc = strip_html_tags(detail.get("item_service_description"))
    indications = strip_html_tags(detail.get("indications_limitations"))
    denials = strip_html_tags(detail.get("reasons_for_denial"))
    cross_ref = strip_html_tags(detail.get("cross_reference"))

    html = f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>CMS NCD {display_id} - {title}</title></head>
<body>
<article data-payer="CMS_MEDICARE" data-policy-id="NCD_{display_id}" data-topic="{topic}" data-effective-date="{eff_date}">
  <h1>CMS National Coverage Determination {display_id}: {title}</h1>
  <section>
    <h2>Policy Overview</h2>
    <p>Payer: CMS Medicare (National Coverage Determination). Policy ID: NCD_{display_id}. Topic: {topic}. Effective Date: {eff_date}. Benefit Category: {benefit or "Medicare Part A/B"}.</p>
  </section>
  <section>
    <h2>Item / Service Description</h2>
    <p>{service_desc or "See CMS Medicare Coverage Database record."}</p>
  </section>
  <section>
    <h2>Indications and Limitations of Coverage</h2>
    <p>{indications or "Not specified in NCD detail."}</p>
  </section>
  <section>
    <h2>Reasons for Denial</h2>
    <p>{denials or "Services not meeting the stated coverage criteria are non-covered."}</p>
  </section>
  <section>
    <h2>Cross References</h2>
    <p>{cross_ref or "None"}</p>
  </section>
</article>
</body>
</html>"""
    return html.encode("utf-8")


class CMSCrawler(BaseCrawler):
    payer_code = "CMS_MEDICARE"

    def crawl(self, session: Session, topics: list[str] | None = None) -> list[StoreResult]:
        topic_filter = set(topics) if topics else None
        results: list[StoreResult] = []
        topic_entries = self.allowlist.get("topics", [])

        with CMSCoverageAPIClient(delay_sec=self.delay_sec) as client:
            # Ensure CMS catalog is populated
            if session.query(RefCMSPolicyORM).filter_by(document_type="NCD").count() == 0:
                upsert_cms_ncd_list(session, client.list_ncds())

            for entry in topic_entries:
                topic_id = entry["id"]
                if topic_filter and topic_id not in topic_filter:
                    continue
                for ncd_display_id in entry.get("cms_ncd_ids", []):
                    ref = session.get(RefCMSPolicyORM, f"NCD_{ncd_display_id}")
                    if ref is None:
                        logger.warning(
                            "NCD display_id not found in ref_cms_policies",
                            extra={"stage": "ingestion", "extra_data": {"display_id": ncd_display_id, "topic": topic_id}},
                        )
                        continue
                    detail = client.get_ncd_detail(ref.document_id, ref.document_version)
                    if not detail:
                        continue

                    raw_html = render_ncd_as_policy_html(detail, topic_id)
                    eff_iso = _normalize_date_to_iso(detail.get("effective_date") or ref.last_updated)
                    source_url = f"{CMS_API_BASE}/v1/data/ncd?ncdid={ref.document_id}&ncdver={ref.document_version}"

                    # Also enrich reference table summary
                    ref.effective_date = eff_iso or ref.effective_date
                    ref.benefit_category = strip_html_tags(detail.get("benefit_category"))[:512]
                    ref.summary_text = strip_html_tags(detail.get("indications_limitations"))[:4000]
                    session.commit()

                    res = self.store_document(
                        session,
                        policy_id=f"NCD_{ncd_display_id}",
                        policy_title=str(detail.get("title") or ref.title),
                        policy_topic=topic_id,
                        source_url=source_url,
                        source_type="live_cms_api",
                        doc_format="html",
                        raw_bytes=raw_html,
                        effective_date=eff_iso,
                        robots_allowed=True,
                        metadata={
                            "cms_document_id": ref.document_id,
                            "cms_document_version": ref.document_version,
                            "cms_display_id": ncd_display_id,
                            "transmittal_number": detail.get("transmittal_number"),
                            "is_real_live_source": True,
                        },
                    )
                    results.append(res)
        return results
