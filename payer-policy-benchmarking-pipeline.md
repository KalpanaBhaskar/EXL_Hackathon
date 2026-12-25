# Payer Policy Benchmarking Pipeline
### A Systematic Design and Build Guide

---

## Table of Contents

1. [Problem Statement](#1-problem-statement)
2. [Solution Overview](#2-solution-overview)
3. [System Architecture](#3-system-architecture)
4. [Data Model / Extraction Schema](#4-data-model--extraction-schema)
5. [Tech Stack](#5-tech-stack)
6. [Repository Structure](#6-repository-structure)
7. [Build Plan — Phase by Phase](#7-build-plan--phase-by-phase)
8. [Validation Set & Accuracy Measurement](#8-validation-set--accuracy-measurement)
9. [Variation Engine Logic](#9-variation-engine-logic)
10. [Traceability & Hallucination Controls](#10-traceability--hallucination-controls)
11. [Testing Strategy](#11-testing-strategy)
12. [Containerization](#12-containerization)
13. [Orchestration & Scheduling](#13-orchestration--scheduling)
14. [Deployment](#14-deployment)
15. [Observability & Cost Control](#15-observability--cost-control)
16. [Legal / Compliance Guardrails](#16-legal--compliance-guardrails)
17. [Evaluation Rubric Mapping](#17-evaluation-rubric-mapping)
18. [Build Checklist](#18-build-checklist)

---

## 1. Problem Statement

US health insurers publish two kinds of policy documents:

- **Coverage policies** — which services are paid for, and under what clinical criteria.
- **Payment policies** — how claims must be coded, bundled, and priced.

For the *same* procedure, payers routinely differ on:

- Coverage decision (covered / not covered / covered with criteria / investigational)
- Prior authorization requirements
- Frequency limits
- Eligible diagnoses (ICD-10)
- Modifier rules and bundling edits

These policies:

- Run to thousands of pages across PDF and HTML
- Change on their own schedules, each with its own effective date
- Are still compared **manually** today

For payment integrity teams, a gap between payers — or between a payer and Medicare — is often the signal that reveals a missed overpayment rule or a new audit angle. Doing this by hand doesn't scale past a handful of topics.

**The task**: build a re-runnable pipeline that ingests public payer and CMS policy documents, extracts them into structured records with an AI/NLP layer, normalizes them against a Medicare baseline, and surfaces payer-to-payer and payer-to-Medicare variation in a dashboard — with every finding traceable to source text and every extraction measured against a hand-labeled validation set.

### Hard constraints (non-negotiable)

| Constraint | Implication |
|---|---|
| Public content only | No login-gated portals; respect `robots.txt`; rate-limit crawling |
| CPT descriptions (AMA) and InterQual/MCG criteria are proprietary | Store code *numbers* only; never store or display licensed descriptions or criteria text verbatim — paraphrase |
| Every fact needs a source citation | Unsourced AI output is treated as a failure, not a finding |
| Policies are versioned | Must track effective dates and diff what changed between versions |
| Budget-capped, re-runnable | No one-off notebooks; everything runs on a schedule and is idempotent |

### Scope for this build

- **Payers**: UnitedHealthcare, Aetna, Cigna, Elevance/Anthem, Humana (pick 3–5 to start)
- **Baseline**: CMS Medicare Coverage Database (NCD/LCD + billing articles)
- **Reference data**: CMS NCCI edits, ICD-10, HCPCS Level II
- **Topics** (10–15): bariatric surgery, sleep studies, genetic testing, spinal fusion/procedures, modifier 25, cardiac rehab, DME categories, etc.

---

## 2. Solution Overview

A six-stage pipeline, each stage independently re-runnable and idempotent:

```
Crawl & Ingest → Parse & Chunk → LLM Extraction → Validate & Score
→ Normalize to Baseline → Variation Engine & Dashboard
```

Design principles:

1. **Deterministic where possible, AI only where necessary.** Code extraction, normalization joins, and variation scoring are rule-based and auditable. The LLM is used only for the genuinely unstructured part: reading free-text criteria and coverage rationale.
2. **Every field carries its source.** The extraction schema makes `source` a required object, not an afterthought — this is what makes "traceability" a property of the data model, not a dashboard feature bolted on later.
3. **Content-hash everything.** Re-crawls, re-parses, and re-extractions only happen when the underlying content actually changed — this keeps the pipeline cheap to re-run and makes "what changed since last version" a native query, not a special job.
4. **Gold set before you tune anything.** The hand-labeled validation set is built in parallel with ingestion, *before* the extraction prompt is finalized, so every prompt iteration is measured against the same ground truth.

---

## 3. System Architecture

```mermaid
flowchart TB
    subgraph EXT["External public sources"]
        A1[Payer policy portals<br/>UHC / Aetna / Cigna / Anthem / Humana]
        A2[CMS Medicare Coverage Database<br/>NCD / LCD / Billing Articles]
        A3[CMS NCCI edits, ICD-10, HCPCS]
    end

    subgraph ING["Ingestion & Storage Layer"]
        B1[Crawler workers<br/>robots.txt + rate limit]
        B2[Raw object store<br/>S3 / MinIO]
        B3[Doc metadata DB<br/>version, hash, effective_date]
    end

    subgraph EXT2["Parsing & Extraction Layer"]
        C1[Parser<br/>PDF/HTML to section chunks]
        C2[LLM extraction<br/>schema-forced JSON + citation]
        C3[Hallucination gate<br/>self-check pass]
    end

    subgraph VAL["Validation Layer"]
        D1[Gold-set scorer<br/>precision / recall per field]
        D2[Human review queue<br/>low-confidence records]
    end

    subgraph NORM["Normalization Layer"]
        E1[Code crosswalk<br/>CPT/HCPCS to canonical service]
        E2[Medicare baseline join<br/>NCD/LCD per service]
    end

    subgraph OUT["Variation Engine & Dashboard"]
        F1[Deterministic diff engine<br/>per field type]
        F2[Variation severity scorer]
        F3[Dashboard UI<br/>drill-down to source]
    end

    A1 --> B1
    A2 --> B1
    A3 --> B1
    B1 --> B2
    B1 --> B3
    B2 --> C1
    C1 --> C2
    C2 --> C3
    C3 --> D1
    D1 --> D2
    D2 --> E1
    E1 --> E2
    E2 --> F1
    F1 --> F2
    F2 --> F3
```

### Layer responsibilities

| Layer | Responsibility | Re-run trigger |
|---|---|---|
| Ingestion & Storage | Fetch, hash, version, archive raw documents | Scheduled crawl (nightly incremental, weekly full) |
| Parsing & Extraction | Turn raw docs into structured JSON with citations | New/changed document detected via hash diff |
| Validation | Score extraction quality, route low-confidence records to humans | Every extraction run + whenever prompt/model changes |
| Normalization | Map payer-specific language to canonical service keys and Medicare baseline | On new/updated extraction or reference table update |
| Variation Engine & Dashboard | Compute and present cross-payer differences | On any upstream change; dashboard reads live from DB |

---

## 4. Data Model / Extraction Schema

This schema is the contract between every stage. Lock it before writing extraction prompts.

```json
{
  "record_id": "uuid",
  "payer": "string",
  "policy_id": "string",
  "policy_title": "string",
  "policy_topic": "string",
  "effective_date": "YYYY-MM-DD",
  "version_hash": "sha256 of source content",
  "superseded_by": "record_id or null",

  "service_description": "string (paraphrased — never the AMA CPT long description verbatim)",
  "cpt_hcpcs_codes": ["string"],
  "icd10_diagnosis_codes": ["string"],

  "coverage_decision": "covered | not_covered | covered_with_criteria | investigational",
  "clinical_criteria_summary": "string (paraphrased — never InterQual/MCG text verbatim)",
  "prior_auth_required": "boolean",
  "frequency_limits": "string or null",
  "modifier_rules": "string or null",
  "bundling_notes": "string or null",

  "source": {
    "doc_id": "string",
    "section_heading": "string",
    "page_number": "int or null",
    "char_offset_start": "int",
    "char_offset_end": "int",
    "excerpt_hash": "sha256 of the raw excerpt (never store the excerpt itself for licensed text)"
  },

  "extraction_confidence": "float 0.0-1.0",
  "hallucination_check_passed": "boolean",
  "needs_human_review": "boolean",
  "reviewed_by": "string or null",
  "reviewed_at": "timestamp or null"
}
```

### Canonical service mapping (normalization join key)

```json
{
  "canonical_service_key": "string, e.g. BARIATRIC_SURGERY_ROUX_EN_Y",
  "cpt_hcpcs_codes": ["string"],
  "topic": "string",
  "medicare_ncd_lcd_id": "string",
  "medicare_coverage_summary": "string (paraphrased)"
}
```

---

## 5. Tech Stack

| Layer | Component | Technology | Rationale |
|---|---|---|---|
| Crawling | Static + dynamic page fetch | Scrapy + Playwright | Scrapy for static HTML/PDF links; Playwright only where a portal renders policy lists via JS |
| Crawling | Politeness | `robots.txt` parser (`reppy` or `urllib.robotparser`), per-domain rate limiter | Hard constraint compliance |
| Orchestration | Scheduling/DAGs | Apache Airflow (or Prefect) | Per-payer, per-topic task granularity; retries; backfills |
| Storage | Raw documents | S3 or MinIO (self-hosted S3-compatible) | Cheap, versionable blob storage |
| Storage | Metadata & structured records | PostgreSQL (JSONB columns for flexible fields) | Relational joins for normalization, JSONB for schema flexibility |
| Storage | Reference data | CMS NCD/LCD, NCCI, ICD-10, HCPCS loaded into Postgres tables | Canonical baseline for normalization |
| Parsing | PDF | `pdfplumber`, `PyMuPDF (fitz)`, `unstructured.io` | Layout-aware chunking (keeps section headers, tables intact) |
| Parsing | HTML | BeautifulSoup + `readability-lxml` | Strips nav/boilerplate, keeps policy body |
| Parsing | OCR fallback | Tesseract or AWS Textract | Scanned PDFs |
| Extraction | LLM | Claude or GPT-4-class model via API, forced structured output (tool-use / JSON schema mode) | Deterministic parseable output; swap-able provider |
| Extraction | Prompt/chain management | LangChain or a thin custom wrapper | Keep this minimal — no need for full RAG since source docs are known, not searched |
| Validation | Labeling tool | Label Studio or Argilla | Team-built gold set, same schema as extraction output |
| Validation | Metrics tracking | MLflow or Weights & Biases | Track precision/recall per field type across prompt iterations |
| Variation engine | Diff logic | Python (pandas, custom rule engine) | Deterministic, auditable — not LLM-judged |
| Dashboard | Frontend | Streamlit (fastest) or React + FastAPI (more polish, drill-down popovers) | Streamlit for MVP/demo; React if productionizing |
| Dashboard | Backend API | FastAPI | Serves normalized records + variation scores to frontend |
| Infra | Containers | Docker, Docker Compose (dev), Kubernetes or ECS (prod) | Reproducibility + the "not a one-off notebook" requirement |
| CI/CD | Pipeline | GitHub Actions | Lint, unit tests, gold-set regression test on every PR |
| Secrets | Config | `.env` + `direnv` locally, AWS Secrets Manager / Vault in prod | No login-gated scraping needed, but API keys still need protecting |

---

## 6. Repository Structure

```
policy-benchmark/
├── docker-compose.yml
├── docker-compose.prod.yml
├── .env.example
├── pyproject.toml
├── README.md
│
├── ingestion/
│   ├── Dockerfile
│   ├── crawlers/
│   │   ├── base_crawler.py
│   │   ├── uhc_crawler.py
│   │   ├── aetna_crawler.py
│   │   ├── cigna_crawler.py
│   │   ├── anthem_crawler.py
│   │   ├── humana_crawler.py
│   │   └── cms_crawler.py
│   ├── config/
│   │   └── allowed_sources.yaml      # payer -> base URL -> crawl rules, robots.txt cache
│   └── storage.py                     # S3/MinIO + Postgres metadata writer
│
├── parsing/
│   ├── Dockerfile
│   ├── pdf_parser.py
│   ├── html_parser.py
│   ├── ocr_fallback.py
│   └── chunker.py                     # section-aware chunking
│
├── extraction/
│   ├── Dockerfile
│   ├── schema.json                    # the extraction schema (source of truth)
│   ├── prompts/
│   │   ├── extraction_prompt.md
│   │   └── hallucination_check_prompt.md
│   ├── extractor.py
│   └── llm_client.py                  # provider-agnostic wrapper
│
├── validation/
│   ├── Dockerfile
│   ├── gold_set/                      # 12-15 hand-labeled policies, schema-matched
│   ├── scorer.py                      # field-level precision/recall
│   └── review_queue.py                # routes low-confidence records
│
├── normalization/
│   ├── Dockerfile
│   ├── reference_data/
│   │   ├── load_ncd_lcd.py
│   │   ├── load_ncci.py
│   │   ├── load_icd10.py
│   │   └── load_hcpcs.py
│   └── service_mapper.py              # canonical service key joins
│
├── variation_engine/
│   ├── Dockerfile
│   ├── diff_rules.py                  # per-field-type diff logic
│   └── severity_scorer.py
│
├── dashboard/
│   ├── Dockerfile
│   ├── api/                           # FastAPI backend
│   └── frontend/                      # Streamlit app or React app
│
├── orchestration/
│   └── dags/
│       ├── ingest_dag.py
│       ├── extract_dag.py
│       └── full_pipeline_dag.py
│
└── tests/
    ├── unit/
    ├── integration/
    └── gold_set_regression/
```

---

## 7. Build Plan — Phase by Phase

### Phase 0 — Scope lock (Days 1–2)

- [ ] Finalize 3–5 payers and 10–15 policy topics
- [ ] Pull and archive each payer's `robots.txt` and terms of use; build the allow-list config
- [ ] Draft and freeze the extraction JSON schema (Section 4) — get team sign-off
- [ ] Set up repo skeleton, Docker Compose dev environment, CI skeleton

### Phase 1 — Ingestion (Days 3–7)

- [ ] Build per-payer crawler classes inheriting from `base_crawler.py`
- [ ] Implement content-hash check: skip re-parse if hash unchanged
- [ ] Write raw docs to S3/MinIO; write metadata (`doc_id`, `payer`, `url`, `fetched_at`, `content_hash`, `effective_date`) to Postgres
- [ ] Build version-chain logic: new hash for existing `policy_id` → mark old record `superseded_by`
- [ ] Smoke test: crawl 1 payer, 2 topics, confirm raw docs land correctly versioned

### Phase 2 — Parsing (Days 5–9, overlaps Phase 1)

- [ ] Build PDF parser preserving section headers and tables
- [ ] Build HTML parser stripping boilerplate
- [ ] Add OCR fallback for scanned PDFs
- [ ] Chunk by section heading — this chunk boundary becomes the citation unit
- [ ] Unit test chunker against 5 sample documents of varying structure

### Phase 3 — Hand-labeled gold set (Days 5–10, runs in parallel, start early)

- [ ] Select 12–15 policies spanning payers and topics
- [ ] Two team members independently label each against the frozen schema in Label Studio
- [ ] Compute Cohen's kappa per field; resolve disagreements to one gold answer
- [ ] Document labeling guidelines (edge cases: ambiguous coverage language, multi-code policies, etc.)
- [ ] Freeze gold set as the fixed regression baseline

### Phase 4 — LLM extraction (Days 8–14)

- [ ] Write extraction prompt: input = one chunk + section heading context; output = schema-forced JSON
- [ ] Add internal-only verbatim excerpt capture (used solely to compute char offsets, never stored or displayed)
- [ ] Run against gold set; compute field-level precision/recall
- [ ] Iterate prompt with few-shot examples drawn from corrected gold-set errors
- [ ] Add hallucination gate: second LLM call checks "does this extracted record contradict the source excerpt?" — flag mismatches as `needs_human_review`

### Phase 5 — Normalization (Days 12–16)

- [ ] Load CMS NCD/LCD, NCCI, ICD-10, HCPCS into Postgres reference tables
- [ ] Build canonical service-key mapping (CPT/HCPCS set + topic tag → one canonical service)
- [ ] Join each canonical service to its matching Medicare NCD/LCD baseline row
- [ ] Validate: spot-check that identical-CPT-code services across payers resolve to the same key

### Phase 6 — Variation engine (Days 15–19)

- [ ] Implement per-field-type diff logic:
  - Boolean fields (coverage, PA required) → exact mismatch flag
  - Set fields (ICD-10 codes) → Jaccard overlap score
  - Free-text fields (criteria) → semantic similarity + below-threshold manual flag
- [ ] Implement severity scoring (1–5), weighted toward payment-integrity relevance (coverage/PA mismatches > frequency-limit mismatches > wording differences)
- [ ] Unit test diff rules against synthetic payer pairs with known expected variation scores

### Phase 7 — Dashboard (Days 18–24)

- [ ] Policy explorer view: filter by topic/payer, show normalized record
- [ ] Source popover: renders the actual PDF page/section image, not raw stored text
- [ ] Variation matrix: services × payers grid, color-coded by severity, click-through to diff + citations
- [ ] Confidence/traceability panel: extraction confidence, review status, version history

### Phase 8 — Hardening & re-runnability (Days 22–28)

- [ ] Wrap all stages in Airflow DAGs with per-payer/per-topic task granularity
- [ ] Add alerting: crawl failures, schema validation failures, confidence-score regressions after prompt/model changes
- [ ] Load-test full pipeline re-run against the full payer/topic matrix
- [ ] Write runbook for adding a 6th payer (should be a config change, not a code change)

---

## 8. Validation Set & Accuracy Measurement

### Building the gold set (requirement: 10–15 policies, hand-labeled)

1. Select policies that span: different payers, different topics, different coverage decisions (covered / not covered / criteria-based), and at least 2–3 policies with known recent version changes.
2. Two independent labelers annotate each policy against the exact extraction schema — not a looser spreadsheet.
3. Compute **Cohen's kappa** per field to quantify labeler agreement before trusting the gold answer.
4. Resolve disagreements via a documented adjudication process; log the reasoning (this documentation is itself part of what's judged).
5. Freeze the gold set as a versioned file; never edit it reactively to make a bad extraction look better — only correct genuine labeling errors with git history.

### Scoring extraction accuracy

| Field type | Metric | Why |
|---|---|---|
| Codes (CPT/HCPCS/ICD-10) | Exact-match precision/recall | These are structured and should be near-perfect; regex-assisted extraction can help |
| Categorical (coverage_decision, prior_auth_required) | Exact-match precision/recall | Low tolerance for error — these drive the variation engine directly |
| Free text (clinical_criteria_summary, modifier_rules) | Fuzzy match (ROUGE-L or embedding cosine similarity) + manual spot-check | Paraphrasing means exact match isn't the right bar |
| Source citation | Resolvability check (does the offset actually point at relevant text) | Binary pass/fail, no partial credit |

Report precision/recall **broken out by field type**, not as one blended number — a reviewer should be able to see "codes: 97% F1, criteria summaries: 82% F1" rather than a single misleading average.

---

## 9. Variation Engine Logic

```python
# diff_rules.py (illustrative)

def diff_boolean(payer_a_value, payer_b_value):
    return {"mismatch": payer_a_value != payer_b_value, "type": "exact"}

def diff_set(payer_a_codes, payer_b_codes):
    a, b = set(payer_a_codes), set(payer_b_codes)
    overlap = len(a & b) / len(a | b) if (a | b) else 1.0
    return {"jaccard_overlap": overlap, "mismatch": overlap < 0.8}

def diff_text(payer_a_text, payer_b_text, embed_fn):
    sim = cosine_similarity(embed_fn(payer_a_text), embed_fn(payer_b_text))
    return {"similarity": sim, "needs_manual_review": sim < 0.6}

SEVERITY_WEIGHTS = {
    "coverage_decision": 5,
    "prior_auth_required": 4,
    "frequency_limits": 3,
    "icd10_diagnosis_codes": 3,
    "modifier_rules": 2,
    "clinical_criteria_summary": 2,
}
```

Severity scoring is **deterministic and documented** — a judge or an auditor should be able to reproduce the score from the raw field diffs without re-running an LLM.

---

## 10. Traceability & Hallucination Controls

1. **Mandatory source block.** No extracted field reaches the dashboard without a populated `source` object. Records failing this check are quarantined, not silently dropped or silently shown.
2. **Excerpt hash, not excerpt text.** For any field sourced from CPT descriptions or InterQual/MCG criteria, store a hash of the excerpt (for reproducibility/audit) and a paraphrase (for display) — never the licensed text itself.
3. **Self-check hallucination gate.** A second, cheaper LLM call re-reads the source chunk and the extracted record and answers "does this record contradict or go beyond what the source says?" A "yes" flips `needs_human_review = true`.
4. **Confidence scoring.** Combine model-reported confidence (if available), the hallucination-gate result, and field-level agreement with regex/rule-based extraction (for codes) into one `extraction_confidence` score.
5. **Human review queue.** Anything below a confidence threshold, or flagged by the hallucination gate, routes to a review queue before it can affect a variation score.

---

## 11. Testing Strategy

| Test type | What it checks | Tooling |
|---|---|---|
| Unit tests | Parsers, chunkers, diff rules, service-key mapping | `pytest` |
| Gold-set regression | Field-level precision/recall doesn't regress on prompt/model change | Custom scorer + CI gate (fail if any field F1 drops >5 points) |
| Citation integrity test | Every non-null field resolves to real source text at its stored offset | Automated check in CI |
| Normalization test | Services with identical CPT codes across payers resolve to the same canonical key | `pytest` fixture with known payer pairs |
| Pipeline integration test | Full DAG run (ingest → dashboard) against a frozen 3-document snapshot | CI job, runs on every PR |
| Load/scale test | Full payer/topic matrix re-run completes within budget and time window | Manual, pre-deployment |

---

## 12. Containerization

### Per-service Dockerfile pattern

```dockerfile
# Example: extraction/Dockerfile
FROM python:3.11-slim

WORKDIR /app

COPY pyproject.toml poetry.lock ./
RUN pip install --no-cache-dir poetry \
    && poetry config virtualenvs.create false \
    && poetry install --no-dev --no-interaction

COPY extraction/ ./extraction/

ENV PYTHONUNBUFFERED=1

CMD ["python", "-m", "extraction.extractor"]
```

Each stage (`ingestion`, `parsing`, `extraction`, `validation`, `normalization`, `variation_engine`, `dashboard`) gets its own Dockerfile and image, built independently so a change to the dashboard doesn't force a rebuild of the crawler.

### docker-compose.yml (development)

```yaml
version: "3.9"

services:
  postgres:
    image: postgres:16
    environment:
      POSTGRES_DB: policy_benchmark
      POSTGRES_USER: app
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
    ports: ["5432:5432"]
    volumes: ["pgdata:/var/lib/postgresql/data"]

  minio:
    image: minio/minio
    command: server /data --console-address ":9001"
    environment:
      MINIO_ROOT_USER: ${MINIO_ROOT_USER}
      MINIO_ROOT_PASSWORD: ${MINIO_ROOT_PASSWORD}
    ports: ["9000:9000", "9001:9001"]
    volumes: ["miniodata:/data"]

  airflow:
    image: apache/airflow:2.9.0
    depends_on: [postgres]
    environment:
      AIRFLOW__CORE__EXECUTOR: LocalExecutor
      AIRFLOW__DATABASE__SQL_ALCHEMY_CONN: postgresql+psycopg2://app:${POSTGRES_PASSWORD}@postgres/policy_benchmark
    volumes:
      - ./orchestration/dags:/opt/airflow/dags
    ports: ["8080:8080"]

  ingestion:
    build: ./ingestion
    depends_on: [postgres, minio]
    env_file: .env

  parsing:
    build: ./parsing
    depends_on: [minio]
    env_file: .env

  extraction:
    build: ./extraction
    depends_on: [postgres]
    env_file: .env

  validation:
    build: ./validation
    depends_on: [postgres]
    env_file: .env

  normalization:
    build: ./normalization
    depends_on: [postgres]
    env_file: .env

  variation_engine:
    build: ./variation_engine
    depends_on: [postgres]
    env_file: .env

  dashboard-api:
    build: ./dashboard/api
    depends_on: [postgres]
    ports: ["8000:8000"]
    env_file: .env

  dashboard-frontend:
    build: ./dashboard/frontend
    depends_on: [dashboard-api]
    ports: ["8501:8501"]

volumes:
  pgdata:
  miniodata:
```

Bring the whole stack up locally with:

```bash
cp .env.example .env            # fill in API keys, DB password, MinIO creds
docker compose up --build
# Airflow UI:   http://localhost:8080
# Dashboard:    http://localhost:8501
# MinIO console: http://localhost:9001
```

### Production variant (docker-compose.prod.yml or Kubernetes)

- Swap `minio` for AWS S3, `postgres` for RDS, local Airflow for managed Airflow (MWAA) or Prefect Cloud
- Push each service image to a registry (ECR/GHCR) via CI on merge to `main`
- Deploy via ECS services or a Kubernetes `Deployment` + `CronJob` (for scheduled crawls) per service
- Externalize secrets to AWS Secrets Manager / Vault — never bake API keys into images

---

## 13. Orchestration & Scheduling

```python
# orchestration/dags/full_pipeline_dag.py (illustrative)

with DAG("policy_benchmark_pipeline",
         schedule_interval="@daily",
         catchup=False) as dag:

    for payer in PAYERS:
        crawl = PythonOperator(
            task_id=f"crawl_{payer}",
            python_callable=run_crawler,
            op_kwargs={"payer": payer},
        )
        parse = PythonOperator(
            task_id=f"parse_{payer}",
            python_callable=run_parser,
            op_kwargs={"payer": payer},
        )
        extract = PythonOperator(
            task_id=f"extract_{payer}",
            python_callable=run_extraction,
            op_kwargs={"payer": payer},
        )
        validate = PythonOperator(
            task_id=f"validate_{payer}",
            python_callable=run_validation,
            op_kwargs={"payer": payer},
        )
        crawl >> parse >> extract >> validate

    normalize = PythonOperator(task_id="normalize", python_callable=run_normalization)
    variation = PythonOperator(task_id="variation_scoring", python_callable=run_variation_engine)

    validate >> normalize >> variation
```

- **Nightly incremental crawl**: content-hash check skips unchanged documents.
- **Weekly full crawl**: catches new policies that weren't linked from previously-crawled index pages.
- **Per-payer task isolation**: one payer's crawl failure doesn't block the others.

---

## 14. Deployment

| Environment | Infra | Notes |
|---|---|---|
| Local/dev | Docker Compose on a laptop | Full stack runs for demo/judging purposes |
| Staging | Single small Kubernetes cluster or ECS, managed Postgres (RDS), S3 | Mirrors prod topology at lower scale |
| Production | Kubernetes (EKS) or ECS, RDS Postgres, S3, managed Airflow (MWAA) or Prefect Cloud | Horizontal scaling per crawler/extraction worker |

Deployment steps:

1. `docker compose build` locally to confirm all images build cleanly.
2. CI (GitHub Actions) builds and pushes images to the registry on merge to `main`.
3. `kubectl apply -f k8s/` (or `ecs deploy`) rolls out the new images.
4. Run the gold-set regression test as a deployment gate — block deploy if extraction accuracy regresses.
5. Smoke-test the dashboard against a staging DB snapshot before flipping traffic to prod.

---

## 15. Observability & Cost Control

- **Logging**: structured JSON logs per stage, shipped to CloudWatch/ELK.
- **Metrics**: crawl success rate, parse failure rate, extraction confidence distribution, review-queue size, LLM token spend per run — tracked in Grafana/Prometheus or a simple MLflow dashboard.
- **Alerting**: crawl failures, schema validation failures, confidence-score drop after a prompt/model change, review queue backing up.
- **Cost control**: cache LLM extraction results keyed by chunk content-hash so unchanged sections are never re-sent to the API; batch extraction calls where the provider supports it; keep a hard monthly token budget with a circuit breaker.

---

## 16. Legal / Compliance Guardrails

- Crawl only pages allowed by `robots.txt`; respect per-site terms of use; no login-gated content.
- Rate-limit all crawlers; identify with a clear User-Agent string.
- Never store or render AMA-owned CPT long descriptions verbatim — code *numbers* only, paraphrased descriptions.
- Never store or render InterQual/MCG criteria text verbatim — paraphrase clinical criteria summaries.
- Every stored "excerpt" for licensed content is a hash, not text, so the system is auditable without being a redistribution vector.
- Maintain an explicit allow-list config (`ingestion/config/allowed_sources.yaml`) as the single source of truth for what's in scope — adding a payer is a config change, not a judgment call made at crawl time.

---

## 17. Evaluation Rubric Mapping

| Criterion | Weight | How this design addresses it |
|---|---|---|
| Extraction accuracy | 25% | Frozen gold set (Section 8), field-level precision/recall, documented labeling/adjudication process |
| Insight quality | 25% | Deterministic, weighted variation severity scoring (Section 9) tied explicitly to payment-integrity relevance |
| Traceability and trust | 20% | Mandatory source block, excerpt hashing, hallucination gate, confidence scoring (Section 10) |
| Engineering | 15% | Containerized per-stage services, Airflow DAGs, content-hash incremental re-runs, CI regression gate |
| Presentation and UX | 15% | Dashboard with policy explorer, variation matrix, source drill-down, confidence/version panel |

---

## 18. Build Checklist

- [ ] Scope locked: payers, topics, allow-list config
- [ ] Extraction schema frozen and versioned
- [ ] Crawlers built and rate-limited, respecting `robots.txt`
- [ ] Raw storage + version/hash tracking working
- [ ] Parsers handling PDF, HTML, and OCR fallback
- [ ] Gold set of 12–15 policies labeled, kappa computed, disagreements adjudicated
- [ ] Extraction prompt tuned against gold set, field-level F1 reported
- [ ] Hallucination gate implemented and tested
- [ ] Normalization tables loaded (NCD/LCD, NCCI, ICD-10, HCPCS)
- [ ] Canonical service-key mapping validated
- [ ] Variation engine diff rules unit tested
- [ ] Dashboard built with source drill-down
- [ ] Full pipeline containerized and composed
- [ ] Airflow DAGs scheduled, alerting wired up
- [ ] CI gold-set regression gate in place
- [ ] Deployment runbook written (including "add a 6th payer" procedure)

---

*End of document.*
