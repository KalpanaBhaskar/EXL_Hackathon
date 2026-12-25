"""Airflow DAG orchestrating the full Payer Policy Benchmarking Pipeline.

Features:
  - Per-payer task isolation (one payer crawl failure does not block others)
  - Nightly incremental crawl (content-hash deduplication skips unchanged docs)
  - Gold-set regression check gate prior to downstream reporting
"""

from __future__ import annotations

from datetime import datetime, timedelta

try:
    from airflow import DAG
    from airflow.operators.python import PythonOperator
except ImportError:  # pragma: no cover - allows syntax/unit validation without Airflow installed
    DAG = None  # type: ignore[assignment]
    PythonOperator = None  # type: ignore[assignment]

PAYERS = ["CMS_MEDICARE", "UHC", "AETNA", "CIGNA", "ANTHEM", "HUMANA"]


def _run_payer_stage(payer: str, stage: str) -> None:
    from common.config import get_settings
    from common.db import RawDocumentORM, get_session_factory
    from extraction.extractor import extract_policy_document
    from extraction.llm_client import GeminiFlashClient
    from ingestion.crawlers.registry import get_crawler
    from ingestion.storage import LocalObjectStore
    from parsing.chunker import parse_and_store_document

    settings = get_settings()
    sf = get_session_factory(settings.database_url)
    store = LocalObjectStore(settings.raw_store_dir)

    with sf() as session:
        if stage == "crawl":
            get_crawler(payer).crawl(session)
        elif stage == "parse":
            docs = session.query(RawDocumentORM).filter_by(payer=payer, is_current=True).all()
            for doc in docs:
                parse_and_store_document(session, store, doc)
        elif stage == "extract":
            client = GeminiFlashClient(settings)
            docs = session.query(RawDocumentORM).filter_by(payer=payer, is_current=True).all()
            for doc in docs:
                chunks = parse_and_store_document(session, store, doc)
                extract_policy_document(session, doc, chunks, llm_client=client, settings=settings)


def _run_normalize() -> None:
    from common.config import get_settings
    from common.db import get_session_factory
    from normalization.service_mapper import run_normalization

    sf = get_session_factory(get_settings().database_url)
    with sf() as session:
        run_normalization(session)


def _run_variation() -> None:
    from common.config import get_settings
    from common.db import get_session_factory
    from variation_engine.engine import run_variation_engine

    sf = get_session_factory(get_settings().database_url)
    with sf() as session:
        run_variation_engine(session, include_unreviewed=False)


def _run_validation_gate() -> None:
    from common.config import get_settings
    from common.db import get_session_factory
    from validation.scorer import evaluate_db_against_gold_set

    sf = get_session_factory(get_settings().database_url)
    with sf() as session:
        result = evaluate_db_against_gold_set(session, persist=True)
        if not result["passed_gate"]:
            raise RuntimeError(f"Gold-set validation gate failed: {result['metrics']}")


if DAG is not None:
    default_args = {
        "owner": "payment-integrity-eng",
        "retries": 2,
        "retry_delay": timedelta(minutes=5),
    }

    with DAG(
        dag_id="policy_benchmark_pipeline",
        default_args=default_args,
        start_date=datetime(2026, 1, 1),
        schedule_interval="@daily",
        catchup=False,
        tags=["policy-benchmark", "payment-integrity"],
    ) as dag:
        extract_tasks = []
        for payer in PAYERS:
            crawl = PythonOperator(
                task_id=f"crawl_{payer.lower()}",
                python_callable=_run_payer_stage,
                op_kwargs={"payer": payer, "stage": "crawl"},
            )
            parse = PythonOperator(
                task_id=f"parse_{payer.lower()}",
                python_callable=_run_payer_stage,
                op_kwargs={"payer": payer, "stage": "parse"},
            )
            extract = PythonOperator(
                task_id=f"extract_{payer.lower()}",
                python_callable=_run_payer_stage,
                op_kwargs={"payer": payer, "stage": "extract"},
            )
            crawl >> parse >> extract
            extract_tasks.append(extract)

        validate = PythonOperator(task_id="validate_gold_set", python_callable=_run_validation_gate)
        normalize = PythonOperator(task_id="normalize_services", python_callable=_run_normalize)
        variation = PythonOperator(task_id="score_variations", python_callable=_run_variation)

        extract_tasks >> validate >> normalize >> variation
