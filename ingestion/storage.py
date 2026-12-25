"""Content-addressed raw document storage and version-chain metadata writer.

Supports local filesystem storage (default zero-setup) with a clean interface
that swaps directly to S3/MinIO in production via RAW_STORAGE_BACKEND.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from common.db import RawDocumentORM
from common.hashing import sha256_bytes
from common.logging_utils import get_logger

logger = get_logger(__name__)


@dataclass(frozen=True)
class StoreResult:
    doc_id: str
    content_hash: str
    storage_path: str
    version_number: int
    is_new_version: bool
    skipped_unchanged: bool
    superseded_doc_id: str | None = None


class LocalObjectStore:
    """Content-addressed blob store mirroring S3/MinIO key layout."""

    def __init__(self, root_dir: Path) -> None:
        self.root_dir = root_dir
        self.root_dir.mkdir(parents=True, exist_ok=True)

    def put_bytes(self, payer: str, policy_id: str, content_hash: str, ext: str, payload: bytes) -> str:
        safe_policy = policy_id.replace("/", "_").replace(":", "_").replace(" ", "_")
        rel = Path(payer.upper()) / safe_policy / f"{content_hash[:16]}.{ext.lstrip('.')}"
        dest = self.root_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.exists():
            dest.write_bytes(payload)
        return rel.as_posix()

    def get_bytes(self, storage_path: str) -> bytes:
        return (self.root_dir / storage_path).read_bytes()

    def get_abs_path(self, storage_path: str) -> Path:
        return self.root_dir / storage_path


def persist_raw_document(
    session: Session,
    object_store: LocalObjectStore,
    *,
    payer: str,
    policy_id: str,
    policy_title: str,
    policy_topic: str,
    source_url: str,
    source_type: str,
    doc_format: str,
    raw_bytes: bytes,
    effective_date: str | None = None,
    robots_allowed: bool = True,
    metadata: dict[str, Any] | None = None,
) -> StoreResult:
    """Persist a raw policy document idempotently with automatic version chaining.

    - If (policy_id, content_hash) already exists -> skip (unchanged).
    - If policy_id exists with a different hash -> create version N+1 and mark old
      current row superseded_by = new_doc_id, is_current = False.
    """
    content_hash = sha256_bytes(raw_bytes)

    existing_same = (
        session.query(RawDocumentORM)
        .filter_by(policy_id=policy_id, content_hash=content_hash)
        .one_or_none()
    )
    if existing_same is not None:
        logger.info(
            "Skipping unchanged document",
            extra={"stage": "ingestion", "extra_data": {"policy_id": policy_id, "hash": content_hash[:12]}},
        )
        return StoreResult(
            doc_id=existing_same.doc_id,
            content_hash=content_hash,
            storage_path=existing_same.storage_path,
            version_number=existing_same.version_number,
            is_new_version=False,
            skipped_unchanged=True,
        )

    storage_path = object_store.put_bytes(payer, policy_id, content_hash, doc_format, raw_bytes)

    previous_versions = (
        session.query(RawDocumentORM)
        .filter_by(policy_id=policy_id)
        .order_by(RawDocumentORM.version_number.desc())
        .all()
    )
    next_version = (previous_versions[0].version_number + 1) if previous_versions else 1
    new_doc_id = f"{policy_id}__v{next_version}__{content_hash[:8]}"

    superseded_doc_id: str | None = None
    for prev in previous_versions:
        if prev.is_current:
            prev.is_current = False
            prev.superseded_by = new_doc_id
            superseded_doc_id = prev.doc_id

    record = RawDocumentORM(
        doc_id=new_doc_id,
        payer=payer.upper(),
        policy_id=policy_id,
        policy_title=policy_title,
        policy_topic=policy_topic,
        source_url=source_url,
        source_type=source_type,
        doc_format=doc_format.lower(),
        storage_path=storage_path,
        content_hash=content_hash,
        effective_date=effective_date,
        version_number=next_version,
        superseded_by=None,
        is_current=True,
        robots_allowed=robots_allowed,
        fetched_at=datetime.now(timezone.utc),
        metadata_json=metadata or {},
    )
    session.add(record)
    session.commit()

    logger.info(
        "Stored policy document version",
        extra={
            "stage": "ingestion",
            "extra_data": {
                "doc_id": new_doc_id,
                "payer": payer,
                "version": next_version,
                "superseded": superseded_doc_id,
            },
        },
    )
    return StoreResult(
        doc_id=new_doc_id,
        content_hash=content_hash,
        storage_path=storage_path,
        version_number=next_version,
        is_new_version=next_version > 1,
        skipped_unchanged=False,
        superseded_doc_id=superseded_doc_id,
    )
