"""SQLAlchemy 2.0 database models supporting both SQLite (local dev) and PostgreSQL (prod)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Float,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    event,
)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class RawDocumentORM(Base):
    """Versioned raw document metadata written by ingestion crawlers."""

    __tablename__ = "raw_documents"

    doc_id = Column(String(128), primary_key=True)
    payer = Column(String(64), nullable=False, index=True)
    policy_id = Column(String(128), nullable=False, index=True)
    policy_title = Column(String(512), nullable=False)
    policy_topic = Column(String(128), nullable=False, index=True)
    source_url = Column(String(1024), nullable=False)
    source_type = Column(String(64), nullable=False)  # live_cms_api | live_payer_web | benchmark_fixture
    doc_format = Column(String(16), nullable=False)  # html | pdf | json | txt
    storage_path = Column(String(1024), nullable=False)
    content_hash = Column(String(64), nullable=False, index=True)
    effective_date = Column(String(10), nullable=True)
    version_number = Column(Integer, nullable=False, default=1)
    superseded_by = Column(String(128), nullable=True)
    is_current = Column(Boolean, nullable=False, default=True, index=True)
    robots_allowed = Column(Boolean, nullable=False, default=True)
    fetched_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)
    metadata_json = Column(JSON, nullable=False, default=dict)

    __table_args__ = (
        UniqueConstraint("policy_id", "content_hash", name="uq_policy_content_hash"),
        Index("ix_raw_docs_payer_topic", "payer", "policy_topic"),
    )


class ParsedChunkORM(Base):
    """Section-aware parsed chunks used as the citation unit for extraction."""

    __tablename__ = "parsed_chunks"

    chunk_id = Column(String(128), primary_key=True)
    doc_id = Column(String(128), nullable=False, index=True)
    section_heading = Column(String(512), nullable=False)
    page_number = Column(Integer, nullable=True)
    char_offset_start = Column(Integer, nullable=False)
    char_offset_end = Column(Integer, nullable=False)
    excerpt_hash = Column(String(64), nullable=False, index=True)
    char_length = Column(Integer, nullable=False)
    table_count = Column(Integer, nullable=False, default=0)
    # Note: text is stored only for public-domain CMS or benchmark fixtures;
    # for licensed third-party excerpts, text is omitted/masked when is_licensed=True.
    is_licensed_restricted = Column(Boolean, nullable=False, default=False)
    chunk_text = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)


class ExtractedRecordORM(Base):
    """Schema-validated extracted policy records (mirrors extraction/schema.json)."""

    __tablename__ = "extracted_records"

    record_id = Column(String(128), primary_key=True)
    payer = Column(String(64), nullable=False, index=True)
    policy_id = Column(String(128), nullable=False, index=True)
    policy_title = Column(String(512), nullable=False)
    policy_topic = Column(String(128), nullable=False, index=True)
    effective_date = Column(String(10), nullable=True)
    version_hash = Column(String(64), nullable=False, index=True)
    superseded_by = Column(String(128), nullable=True)

    service_description = Column(Text, nullable=False)
    cpt_hcpcs_codes = Column(JSON, nullable=False, default=list)
    icd10_diagnosis_codes = Column(JSON, nullable=False, default=list)

    coverage_decision = Column(String(64), nullable=False, index=True)
    clinical_criteria_summary = Column(Text, nullable=False)
    prior_auth_required = Column(Boolean, nullable=False, default=False)
    frequency_limits = Column(Text, nullable=True)
    modifier_rules = Column(Text, nullable=True)
    bundling_notes = Column(Text, nullable=True)

    source_json = Column(JSON, nullable=False)
    extraction_confidence = Column(Float, nullable=False, index=True)
    hallucination_check_passed = Column(Boolean, nullable=False, default=True)
    needs_human_review = Column(Boolean, nullable=False, default=False, index=True)
    review_status = Column(String(32), nullable=False, default="approved")  # approved|pending|rejected|quarantined
    quarantine_reason = Column(Text, nullable=True)
    reviewed_by = Column(String(128), nullable=True)
    reviewed_at = Column(String(64), nullable=True)

    extraction_model = Column(String(128), nullable=False, default="unknown")
    extraction_mode = Column(String(32), nullable=False, default="gemini_flash")  # gemini_flash|cache|offline_rule
    canonical_service_key = Column(String(128), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)

    def to_schema_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "payer": self.payer,
            "policy_id": self.policy_id,
            "policy_title": self.policy_title,
            "policy_topic": self.policy_topic,
            "effective_date": self.effective_date,
            "version_hash": self.version_hash,
            "superseded_by": self.superseded_by,
            "service_description": self.service_description,
            "cpt_hcpcs_codes": list(self.cpt_hcpcs_codes or []),
            "icd10_diagnosis_codes": list(self.icd10_diagnosis_codes or []),
            "coverage_decision": self.coverage_decision,
            "clinical_criteria_summary": self.clinical_criteria_summary,
            "prior_auth_required": bool(self.prior_auth_required),
            "frequency_limits": self.frequency_limits,
            "modifier_rules": self.modifier_rules,
            "bundling_notes": self.bundling_notes,
            "source": dict(self.source_json or {}),
            "extraction_confidence": float(self.extraction_confidence),
            "hallucination_check_passed": bool(self.hallucination_check_passed),
            "needs_human_review": bool(self.needs_human_review),
            "reviewed_by": self.reviewed_by,
            "reviewed_at": self.reviewed_at,
        }


class LLMCacheORM(Base):
    """Content-hash keyed cache so unchanged chunks are never re-sent to the Gemini API."""

    __tablename__ = "llm_cache"

    cache_key = Column(String(64), primary_key=True)
    model_name = Column(String(128), nullable=False)
    prompt_version = Column(String(64), nullable=False)
    response_json = Column(JSON, nullable=False)
    input_tokens = Column(Integer, nullable=False, default=0)
    output_tokens = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)


class LLMUsageLedgerORM(Base):
    """Tracks every LLM call for cost control and monthly budget circuit breaker."""

    __tablename__ = "llm_usage_ledger"

    id = Column(Integer, primary_key=True, autoincrement=True)
    month_key = Column(String(7), nullable=False, index=True)  # YYYY-MM
    stage = Column(String(64), nullable=False)  # extraction | hallucination_check
    model_name = Column(String(128), nullable=False)
    doc_id = Column(String(128), nullable=True)
    cache_hit = Column(Boolean, nullable=False, default=False)
    input_tokens = Column(Integer, nullable=False, default=0)
    output_tokens = Column(Integer, nullable=False, default=0)
    estimated_cost_usd = Column(Float, nullable=False, default=0.0)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)


class RefICD10CMORM(Base):
    """Public-domain CDC/NCHS FY2026 ICD-10-CM code set."""

    __tablename__ = "ref_icd10cm"

    code = Column(String(16), primary_key=True)
    code_nodot = Column(String(16), nullable=False, index=True)
    short_desc = Column(String(256), nullable=False)
    long_desc = Column(Text, nullable=True)
    chapter_prefix = Column(String(1), nullable=False, index=True)
    fiscal_year = Column(Integer, nullable=False, default=2026)
    is_billable = Column(Boolean, nullable=False, default=True)
    source_url = Column(String(512), nullable=False)


class RefCMSPolicyORM(Base):
    """CMS Medicare Coverage Database baseline entries (NCD / LCD)."""

    __tablename__ = "ref_cms_policies"

    cms_key = Column(String(64), primary_key=True)  # e.g., NCD_100.1 or LCD_L33090
    document_type = Column(String(16), nullable=False, index=True)  # NCD | LCD
    document_id = Column(Integer, nullable=False)
    document_version = Column(Integer, nullable=False)
    display_id = Column(String(64), nullable=False, index=True)
    title = Column(String(512), nullable=False)
    chapter = Column(String(32), nullable=True)
    contractor = Column(String(256), nullable=True)
    last_updated = Column(String(32), nullable=True)
    effective_date = Column(String(32), nullable=True)
    benefit_category = Column(String(512), nullable=True)
    source_url = Column(String(1024), nullable=False)
    summary_text = Column(Text, nullable=True)
    raw_metadata = Column(JSON, nullable=False, default=dict)


class RefHCPCSCodeORM(Base):
    """HCPCS Level II reference table (codes only where AMA-restricted)."""

    __tablename__ = "ref_hcpcs"

    code = Column(String(16), primary_key=True)
    code_system = Column(String(16), nullable=False)  # HCPCS_II | CPT_NUMBER_ONLY
    topic = Column(String(128), nullable=True, index=True)
    paraphrased_label = Column(String(256), nullable=False)
    is_licensed_ama = Column(Boolean, nullable=False, default=False)


class RefNCCIEditORM(Base):
    """CMS NCCI Procedure-to-Procedure (PTP) bundling edit reference."""

    __tablename__ = "ref_ncci_edits"

    id = Column(Integer, primary_key=True, autoincrement=True)
    column1_code = Column(String(16), nullable=False, index=True)
    column2_code = Column(String(16), nullable=False, index=True)
    modifier_indicator = Column(String(4), nullable=False)  # 0=not allowed, 1=allowed w/ mod, 9=N/A
    effective_date = Column(String(10), nullable=False)
    rationale = Column(String(256), nullable=False)

    __table_args__ = (UniqueConstraint("column1_code", "column2_code", name="uq_ncci_pair"),)


class CanonicalServiceORM(Base):
    """Canonical service crosswalk joining payers to the Medicare NCD/LCD baseline."""

    __tablename__ = "canonical_services"

    canonical_service_key = Column(String(128), primary_key=True)
    display_name = Column(String(256), nullable=False)
    topic = Column(String(128), nullable=False, index=True)
    cpt_hcpcs_codes = Column(JSON, nullable=False, default=list)
    medicare_ncd_lcd_id = Column(String(64), nullable=True)
    medicare_coverage_decision = Column(String(64), nullable=True)
    medicare_prior_auth_required = Column(Boolean, nullable=True)
    medicare_frequency_limits = Column(Text, nullable=True)
    medicare_icd10_codes = Column(JSON, nullable=False, default=list)
    medicare_modifier_rules = Column(Text, nullable=True)
    medicare_coverage_summary = Column(Text, nullable=False, default="")


class VariationFindingORM(Base):
    """Deterministic cross-payer & payer-vs-Medicare variation findings."""

    __tablename__ = "variation_findings"

    finding_id = Column(String(128), primary_key=True)
    canonical_service_key = Column(String(128), nullable=False, index=True)
    topic = Column(String(128), nullable=False, index=True)
    comparison_type = Column(String(32), nullable=False, index=True)  # payer_vs_medicare | payer_vs_payer
    payer_a = Column(String(64), nullable=False, index=True)
    payer_b = Column(String(64), nullable=False, index=True)
    record_a_id = Column(String(128), nullable=True)
    record_b_id = Column(String(128), nullable=True)
    severity_score = Column(Integer, nullable=False, index=True)  # 1..5
    weighted_risk_points = Column(Float, nullable=False)
    mismatched_fields = Column(JSON, nullable=False, default=list)
    field_diffs = Column(JSON, nullable=False, default=dict)
    payment_integrity_signal = Column(Text, nullable=False)
    computed_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)


class ValidationRunORM(Base):
    """Persisted gold-set evaluation metrics across prompt/model iterations."""

    __tablename__ = "validation_runs"

    run_id = Column(String(128), primary_key=True)
    model_name = Column(String(128), nullable=False)
    prompt_version = Column(String(64), nullable=False)
    gold_set_version = Column(String(64), nullable=False)
    record_count = Column(Integer, nullable=False)
    metrics_json = Column(JSON, nullable=False)
    passed_gate = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)


def create_db_engine(database_url: str) -> Engine:
    connect_args = {"check_same_thread": False} if database_url.startswith("sqlite") else {}
    engine = create_engine(database_url, future=True, pool_pre_ping=True, connect_args=connect_args)
    if database_url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _set_sqlite_pragma(dbapi_conn: Any, _record: Any) -> None:
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()
    return engine


def init_db(database_url: str) -> Engine:
    engine = create_db_engine(database_url)
    Base.metadata.create_all(engine)
    return engine


def get_session_factory(database_url: str) -> sessionmaker[Session]:
    engine = init_db(database_url)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
