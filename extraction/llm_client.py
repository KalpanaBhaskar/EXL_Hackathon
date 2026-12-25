"""Provider-agnostic LLM client defaulting to Google Gemini Flash API with caching & budget control."""

from __future__ import annotations

import os
import re
import time
from datetime import datetime, timezone
from typing import Any, Literal, TypeVar

from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session
from tenacity import retry, stop_after_attempt, wait_exponential

from common.config import Settings, get_settings
from common.db import LLMCacheORM, LLMUsageLedgerORM
from common.hashing import sha256_json
from common.logging_utils import get_logger

logger = get_logger(__name__)

T = TypeVar("T", bound=BaseModel)

# Approximate published pricing per 1M tokens (USD) for observability / budget estimates
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-3.5-flash": (0.15, 0.60),
    "gemini-3.5-flash-lite": (0.10, 0.40),
    "gemini-flash-latest": (0.15, 0.60),
}


class BudgetExceededError(RuntimeError):
    """Raised when the monthly LLM token budget circuit breaker trips."""


class LLMExtractionPayload(BaseModel):
    """Structured JSON schema passed directly to Gemini Flash structured output."""

    service_description: str = Field(description="Concise paraphrased service description; never AMA CPT verbatim.")
    effective_date: str | None = Field(default=None, description="Effective date in YYYY-MM-DD format if stated, else null.")
    cpt_hcpcs_codes: list[str] = Field(default_factory=list, description="5-char uppercase CPT/HCPCS code numbers only.")
    icd10_diagnosis_codes: list[str] = Field(default_factory=list, description="ICD-10-CM diagnosis codes explicitly in source text.")
    coverage_decision: Literal["covered", "not_covered", "covered_with_criteria", "investigational"]
    clinical_criteria_summary: str = Field(description="Concise paraphrased clinical criteria; never InterQual/MCG verbatim.")
    prior_auth_required: bool = Field(description="True only if prior authorization/pre-cert is explicitly required.")
    frequency_limits: str | None = Field(default=None, description="Frequency or session limits if explicitly stated.")
    modifier_rules: str | None = Field(default=None, description="Modifier billing rules if explicitly stated.")
    bundling_notes: str | None = Field(default=None, description="Bundling/NCCI notes if explicitly stated.")
    model_confidence: float = Field(default=0.85, ge=0.0, le=1.0)


class HallucinationCheckPayload(BaseModel):
    """Structured result from the second-pass verification model."""

    passed: bool
    contradictions: list[str] = Field(default_factory=list)
    reasoning: str


class LLMCallResult(BaseModel):
    model_config = {"arbitrary_types_allowed": True}
    payload: Any
    model_name: str
    cache_hit: bool
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: float


def estimate_cost_usd(model_name: str, input_tokens: int, output_tokens: int) -> float:
    in_rate, out_rate = MODEL_PRICING_PER_1M.get(model_name, (0.20, 0.80))
    return (input_tokens * in_rate + output_tokens * out_rate) / 1_000_000.0


def current_month_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def get_monthly_token_usage(session: Session, month_key: str | None = None) -> int:
    mk = month_key or current_month_key()
    total = (
        session.query(
            func.coalesce(func.sum(LLMUsageLedgerORM.input_tokens + LLMUsageLedgerORM.output_tokens), 0)
        )
        .filter(LLMUsageLedgerORM.month_key == mk, LLMUsageLedgerORM.cache_hit.is_(False))
        .scalar()
    )
    return int(total or 0)


class GeminiFlashClient:
    """Thin wrapper over google-genai with content-hash caching, RPM pacing, & monthly token circuit breaker."""

    def __init__(self, settings: Settings | None = None, min_interval_sec: float | None = None) -> None:
        self.settings = settings or get_settings()
        self._genai_client: Any = None
        self.min_interval_sec = (
            min_interval_sec
            if min_interval_sec is not None
            else float(os.getenv("GEMINI_MIN_INTERVAL_SEC", "4.3"))
        )
        self._last_model_call: dict[str, float] = {}

    def _pace_model(self, model_name: str) -> None:
        last = self._last_model_call.get(model_name, 0.0)
        elapsed = time.monotonic() - last
        if elapsed < self.min_interval_sec:
            time.sleep(self.min_interval_sec - elapsed)
        self._last_model_call[model_name] = time.monotonic()

    def _get_client(self) -> Any:
        if self._genai_client is None:
            if not self.settings.gemini_api_key:
                raise RuntimeError("GEMINI_API_KEY is not set.")
            from google import genai

            self._genai_client = genai.Client(api_key=self.settings.gemini_api_key)
        return self._genai_client

    def _check_budget(self, session: Session) -> None:
        used = get_monthly_token_usage(session)
        if used >= self.settings.llm_monthly_token_budget:
            raise BudgetExceededError(
                f"Monthly LLM token budget exceeded: {used:,} / {self.settings.llm_monthly_token_budget:,}"
            )

    def _invoke_gemini(
        self,
        *,
        model_name: str,
        prompt: str,
        response_schema: type[T],
    ) -> tuple[T, int, int]:
        client = self._get_client()
        last_exc: Exception | None = None
        for attempt in range(4):
            self._pace_model(model_name)
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config={
                        "response_mime_type": "application/json",
                        "response_schema": response_schema,
                        "temperature": 0.0,
                    },
                )
                usage = getattr(response, "usage_metadata", None)
                in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
                out_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
                parsed = getattr(response, "parsed", None)
                if parsed is None:
                    parsed = response_schema.model_validate_json(response.text)
                elif not isinstance(parsed, response_schema):
                    parsed = response_schema.model_validate(parsed)
                return parsed, in_tok, out_tok
            except Exception as exc:
                last_exc = exc
                msg = str(exc)
                if "429" in msg or "RESOURCE_EXHAUSTED" in msg:
                    m_delay = re.search(r"retry in (\d+(?:\.\d+)?)s", msg, re.IGNORECASE)
                    sleep_s = float(m_delay.group(1)) + 1.5 if m_delay else min(60.0, 10.0 * (attempt + 1))
                    logger.warning(
                        "Gemini 429 rate limit; backing off",
                        extra={"stage": "extraction", "extra_data": {"model": model_name, "sleep_s": round(sleep_s, 1)}},
                    )
                    time.sleep(sleep_s)
                    continue
                if attempt < 3:
                    time.sleep(2.0 ** attempt)
                    continue
                raise
        raise RuntimeError(f"Gemini call failed after retries: {last_exc}") from last_exc

    def generate_structured(
        self,
        session: Session,
        *,
        stage: str,
        model_name: str,
        prompt_version: str,
        prompt: str,
        response_schema: type[T],
        doc_id: str | None = None,
    ) -> LLMCallResult:
        cache_key = sha256_json(
            {"model": model_name, "prompt_version": prompt_version, "stage": stage, "prompt": prompt}
        )

        if self.settings.llm_cache_enabled:
            cached = session.get(LLMCacheORM, cache_key)
            if cached is not None:
                session.add(
                    LLMUsageLedgerORM(
                        month_key=current_month_key(),
                        stage=stage,
                        model_name=model_name,
                        doc_id=doc_id,
                        cache_hit=True,
                        input_tokens=0,
                        output_tokens=0,
                        estimated_cost_usd=0.0,
                    )
                )
                session.commit()
                return LLMCallResult(
                    payload=response_schema.model_validate(cached.response_json),
                    model_name=model_name,
                    cache_hit=True,
                    input_tokens=0,
                    output_tokens=0,
                    estimated_cost_usd=0.0,
                )

        self._check_budget(session)
        parsed, in_tok, out_tok = self._invoke_gemini(
            model_name=model_name, prompt=prompt, response_schema=response_schema
        )
        cost = estimate_cost_usd(model_name, in_tok, out_tok)

        if self.settings.llm_cache_enabled:
            session.merge(
                LLMCacheORM(
                    cache_key=cache_key,
                    model_name=model_name,
                    prompt_version=prompt_version,
                    response_json=parsed.model_dump(mode="json"),
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                )
            )
        session.add(
            LLMUsageLedgerORM(
                month_key=current_month_key(),
                stage=stage,
                model_name=model_name,
                doc_id=doc_id,
                cache_hit=False,
                input_tokens=in_tok,
                output_tokens=out_tok,
                estimated_cost_usd=cost,
            )
        )
        session.commit()
        return LLMCallResult(
            payload=parsed,
            model_name=model_name,
            cache_hit=False,
            input_tokens=in_tok,
            output_tokens=out_tok,
            estimated_cost_usd=cost,
        )
