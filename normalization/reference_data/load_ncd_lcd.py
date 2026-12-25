"""Loader for CMS Medicare Coverage Database (NCD / LCD) via https://api.coverage.cms.gov/.

All NCD/LCD metadata comes from official public CMS endpoints. License-agreement
Bearer tokens are fetched automatically when accessing protected LCD/article sub-routes.
"""

from __future__ import annotations

import re
import time
from typing import Any

import httpx
from sqlalchemy.orm import Session
from tenacity import retry, stop_after_attempt, wait_exponential

from common.config import get_settings
from common.db import RefCMSPolicyORM, get_session_factory
from common.logging_utils import get_logger

logger = get_logger(__name__)

CMS_API_BASE = "https://api.coverage.cms.gov"


def strip_html_tags(raw: str | None) -> str:
    if not raw:
        return ""
    cleaned = re.sub(r"<br\s*/?>", "\n", raw, flags=re.IGNORECASE)
    cleaned = re.sub(r"</p\s*>", "\n\n", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = cleaned.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


class CMSCoverageAPIClient:
    """Polite, rate-limited client for the official CMS Coverage API v1."""

    def __init__(self, delay_sec: float = 0.25, timeout: int = 30) -> None:
        settings = get_settings()
        self.base_url = CMS_API_BASE
        self.delay_sec = delay_sec
        self._last_request_ts = 0.0
        self._license_token: str | None = None
        self._license_token_ts = 0.0
        self._client = httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": settings.crawler_user_agent, "Accept": "application/json"},
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "CMSCoverageAPIClient":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def _throttle(self) -> None:
        elapsed = time.monotonic() - self._last_request_ts
        if elapsed < self.delay_sec:
            time.sleep(self.delay_sec - elapsed)
        self._last_request_ts = time.monotonic()

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=0.5, min=0.5, max=4))
    def _get_json(self, path: str, params: dict[str, Any] | None = None, auth: bool = False) -> dict[str, Any]:
        self._throttle()
        headers: dict[str, str] = {}
        if auth:
            headers["Authorization"] = f"Bearer {self.get_license_token()}"
        url = f"{self.base_url}{path}" if path.startswith("/") else f"{self.base_url}/{path}"
        resp = self._client.get(url, params=params, headers=headers)
        resp.raise_for_status()
        return resp.json()

    def get_license_token(self) -> str:
        """Obtain (and cache for 50 min) the AMA/ADA/AHA license agreement Bearer token."""
        if self._license_token and (time.monotonic() - self._license_token_ts) < 3000:
            return self._license_token
        payload = self._get_json("/v1/metadata/license-agreement", auth=False)
        data = payload.get("data") or []
        if not data or not data[0].get("Token"):
            raise RuntimeError(f"Unexpected license-agreement response: {payload.get('meta')}")
        self._license_token = data[0]["Token"]
        self._license_token_ts = time.monotonic()
        return self._license_token

    def list_ncds(self) -> list[dict[str, Any]]:
        payload = self._get_json("/v1/reports/national-coverage-ncd/", auth=False)
        return list(payload.get("data") or [])

    def get_ncd_detail(self, ncd_id: int, ncd_ver: int) -> dict[str, Any] | None:
        payload = self._get_json(
            "/v1/data/ncd",
            params={"ncdid": ncd_id, "ncdver": ncd_ver},
            auth=False,
        )
        data = payload.get("data") or []
        return data[0] if data else None

    def list_final_lcds(self) -> list[dict[str, Any]]:
        payload = self._get_json("/v1/reports/local-coverage-final-lcds/", auth=False)
        return list(payload.get("data") or [])

    def get_lcd_detail(self, lcd_id: int, lcd_ver: int) -> dict[str, Any] | None:
        payload = self._get_json(
            "/v1/data/lcd",
            params={"lcdid": lcd_id, "lcdver": lcd_ver},
            auth=True,
        )
        data = payload.get("data") or []
        return data[0] if data else None

    def get_lcd_children(self, child_path: str) -> list[dict[str, Any]]:
        path = child_path if child_path.startswith("/v1/") else f"/v1{child_path}"
        payload = self._get_json(path, auth=True)
        return list(payload.get("data") or [])


def upsert_cms_ncd_list(session: Session, items: list[dict[str, Any]]) -> int:
    count = 0
    for item in items:
        display_id = str(item.get("document_display_id") or item.get("document_id"))
        cms_key = f"NCD_{display_id}"
        url = f"{CMS_API_BASE}/v1{item['url']}" if item.get("url", "").startswith("/") else item.get("url", CMS_API_BASE)
        existing = session.get(RefCMSPolicyORM, cms_key)
        if existing is None:
            existing = RefCMSPolicyORM(
                cms_key=cms_key,
                document_type="NCD",
                document_id=int(item["document_id"]),
                document_version=int(item.get("document_version") or 1),
                display_id=display_id,
                title=str(item.get("title") or ""),
                chapter=str(item.get("chapter") or ""),
                last_updated=str(item.get("last_updated") or ""),
                source_url=url,
                raw_metadata=item,
            )
            session.add(existing)
        else:
            existing.document_version = int(item.get("document_version") or existing.document_version)
            existing.title = str(item.get("title") or existing.title)
            existing.last_updated = str(item.get("last_updated") or existing.last_updated)
            existing.source_url = url
            existing.raw_metadata = item
        count += 1
    session.commit()
    return count


def upsert_cms_lcd_list(session: Session, items: list[dict[str, Any]]) -> int:
    count = 0
    for item in items:
        display_id = str(item.get("document_display_id") or item.get("document_id"))
        cms_key = f"LCD_{display_id}"
        url = f"{CMS_API_BASE}/v1{item['url']}" if item.get("url", "").startswith("/") else item.get("url", CMS_API_BASE)
        existing = session.get(RefCMSPolicyORM, cms_key)
        if existing is None:
            existing = RefCMSPolicyORM(
                cms_key=cms_key,
                document_type="LCD",
                document_id=int(item["document_id"]),
                document_version=int(item.get("document_version") or 1),
                display_id=display_id,
                title=str(item.get("title") or ""),
                contractor=str(item.get("contractor_name_type") or ""),
                last_updated=str(item.get("updated_on") or ""),
                effective_date=str(item.get("effective_date") or ""),
                source_url=url,
                raw_metadata=item,
            )
            session.add(existing)
        else:
            existing.document_version = int(item.get("document_version") or existing.document_version)
            existing.title = str(item.get("title") or existing.title)
            existing.contractor = str(item.get("contractor_name_type") or existing.contractor)
            existing.last_updated = str(item.get("updated_on") or existing.last_updated)
            existing.effective_date = str(item.get("effective_date") or existing.effective_date)
            existing.source_url = url
            existing.raw_metadata = item
        count += 1
    session.commit()
    return count


def enrich_ncd_detail_in_db(session: Session, client: CMSCoverageAPIClient, display_id: str) -> RefCMSPolicyORM | None:
    """Fetch full text metadata for one NCD and persist summary + effective date."""
    rec = session.get(RefCMSPolicyORM, f"NCD_{display_id}")
    if rec is None:
        return None
    detail = client.get_ncd_detail(rec.document_id, rec.document_version)
    if not detail:
        return rec
    combined = "\n\n".join(
        filter(
            None,
            [
                strip_html_tags(detail.get("item_service_description")),
                strip_html_tags(detail.get("indications_limitations")),
                strip_html_tags(detail.get("reasons_for_denial")),
            ],
        )
    )
    rec.summary_text = combined[:4000]
    rec.effective_date = str(detail.get("effective_date") or rec.effective_date or "")
    rec.benefit_category = str(detail.get("benefit_category") or "")[:512]
    meta = dict(rec.raw_metadata or {})
    meta["transmittal_number"] = detail.get("transmittal_number")
    meta["transmittal_url"] = detail.get("transmittal_url")
    meta["implementation_date"] = detail.get("implementation_date")
    rec.raw_metadata = meta
    session.commit()
    return rec


def run_load_cms_catalog(include_lcds: bool = True) -> dict[str, int]:
    settings = get_settings()
    session_factory = get_session_factory(settings.database_url)
    with CMSCoverageAPIClient() as client, session_factory() as session:
        ncds = client.list_ncds()
        ncd_count = upsert_cms_ncd_list(session, ncds)
        lcd_count = 0
        if include_lcds:
            lcds = client.list_final_lcds()
            lcd_count = upsert_cms_lcd_list(session, lcds)
    result = {"ncds_loaded": ncd_count, "lcds_loaded": lcd_count}
    logger.info("Loaded CMS NCD/LCD catalog", extra={"stage": "ref_cms", "extra_data": result})
    return result


if __name__ == "__main__":
    print(run_load_cms_catalog(include_lcds=True))
