# Build Log — Payer Policy Benchmarking Pipeline

Systematic record of every functionality built, architectural decision, data source verified, test run, and accuracy metric — starting from an empty repo.

## Environment & External Source Verification (2026-12-25)

- **OS / Runtime**: Windows, Python 3.13.5, `uv`, Docker Desktop, Git
- **LLM Provider**: Google Gemini Flash API (`google-genai` SDK) — `GEMINI_API_KEY` detected in environment (never committed or logged)
  - Primary extraction model: `gemini-2.5-flash` (structured JSON output)
  - Secondary verification/hallucination gate model: `gemini-2.5-flash-lite` (lower cost)
- **Live External Sources Verified**:
  1. **CMS Coverage API** (`https://api.coverage.cms.gov/`):
     - `GET /v1/metadata/license-agreement` → Returns 1-hour Bearer `Token` (AMA/ADA/AHA agreement)
     - `GET /v1/reports/national-coverage-ncd/` → Live JSON list of all Medicare NCDs
     - `GET /v1/data/ncd?ncdid={id}&ncdver={ver}` → Full NCD detail (`item_service_description`, `indications_limitations`, `reasons_for_denial`, `effective_date`, `revision_history`)
     - `GET /v1/reports/local-coverage-final-lcds/` → Live JSON list of 935 final Medicare LCDs
     - `GET /v1/data/lcd?lcdid={id}&lcdver={ver}` (Bearer token) → LCD fields & child endpoints
  2. **CDC/NCHS ICD-10-CM FY2026** (`https://ftp.cdc.gov/pub/Health_Statistics/NCHS/Publications/ICD10CM/2026/`):
     - Verified directory listing including `icd10cm-Code Descriptions-2026.zip` (2.2 MB), `icd10cm-addenda-2026.zip` (799 KB), `ICD-10-CM-October-2025-Guidelines.pdf`, `ICD-10-CM-CONVERSION-TABLE-FY2026.xlsx`, `POAexemptCodesFY26.zip`

---

## Phase 1 — Repo Scaffold, Schema Lock & Core Infrastructure

- **Built**:
  - `pyproject.toml`, `.env.example`, `.gitignore`
  - `extraction/schema.json` — Frozen JSON Schema Draft 2020-12 contract matching Section 4 of the design spec (required `source` block, SHA-256 `excerpt_hash`, strict regex for CPT/HCPCS and ICD-10-CM codes, coverage decision enum, confidence & review fields)
  - `common/config.py` — Environment-driven settings (SQLite local default, PostgreSQL override, Gemini model config, token budget, crawler politeness)
  - `common/logging_utils.py` — Structured JSON logger
  - `common/hashing.py` — SHA-256 content, normalized text, and JSON hashing utilities
  - `common/models.py` — Pydantic v2 domain models (`ExtractedPolicyRecord`, `SourceCitation`, `CanonicalService`, `SectionChunk`) + JSON Schema validator
  - `common/db.py` — SQLAlchemy 2.0 ORM schema (12 tables: `raw_documents`, `parsed_chunks`, `extracted_records`, `llm_cache`, `llm_usage_ledger`, `ref_icd10cm`, `ref_cms_policies`, `ref_hcpcs`, `ref_ncci_edits`, `canonical_services`, `variation_findings`, `validation_runs`)
- **Compliance Design**:
  - Never store AMA CPT long descriptions or InterQual/MCG criteria text verbatim — only code numbers, paraphrased summaries, and SHA-256 `excerpt_hash`.
  - Real public-domain sources (`CMS_MEDICARE`, CDC FY2026 `ICD-10-CM`) are explicitly distinguished via `source_type` from commercial payer benchmark fixtures.

---

## Phase 2 — Live Reference Data Loaders (`normalization/reference_data/`)

- **Built**: `load_icd10.py`, `load_ncd_lcd.py`, `load_hcpcs.py`, `load_ncci.py`
- **Live Data Loaded**:
  - **98,186 FY2026 ICD-10-CM codes** downloaded & parsed from CDC FTP (`icd10cm-order-2026.txt`, billable leaf flag + short/long descriptions)
  - **345 CMS NCDs + 935 final CMS LCDs** (1,280 total Medicare policies) from `https://api.coverage.cms.gov/`
  - **33 HCPCS / CPT-number-only** reference entries (zero verbatim AMA descriptions)
  - **10 CMS NCCI PTP bundling edits** (with TSV/CSV loader for full quarterly files)
- **Tests**: `tests/unit/test_schema_and_refs.py` — 6 passed in 2.31s

---

## Phase 3 — Polite Ingestion, Versioning & Real CMS Crawler (`ingestion/`)

- **Built**: `allowed_sources.yaml`, `storage.py` (content-addressed blob store + `superseded_by` version chaining), `base_crawler.py` (`robots.txt` + per-domain rate limiter + User-Agent), `cms_crawler.py` (live API), `payer_fixture_crawler.py`, `uhc_crawler.py`, `aetna_crawler.py`, `cigna_crawler.py`, `anthem_crawler.py`, `humana_crawler.py`, `registry.py` (config-driven 6th-payer support)
- **Live Crawl Verified**: **12 real CMS NCDs** fetched directly from `api.coverage.cms.gov` (`100.1`, `240.4.1`, `90.2`, `150.13`, `20.10.1`, `30.3.3`, `20.29`, `280.8`, `40.2`, `220.6.19`, `160.18`, `220.4`)
- **Commercial Fixtures**: 37 benchmark fixtures generated across 5 payers × 13 topics (`scripts/generate_benchmark_fixtures.py`). **32/32 unique ICD-10-CM codes verified valid against live CDC FY2026 table (`INVALID_IN_FY2026: {}`).**
- **Tests**: `tests/unit/test_ingestion.py` — 3 passed in 1.71s

---

## Phase 4 — Layout-Aware Parsing & Section-Aware Chunking (`parsing/`)

- **Built**: `html_parser.py` (`lxml` boilerplate stripping + heading & table preservation), `pdf_parser.py` (`PyMuPDF` + `pdfplumber` tables), `ocr_fallback.py` (`pytesseract` graceful fallback), `chunker.py` (offset-bounded `SectionChunk` with SHA-256 `excerpt_hash`)
- **Live Run**: 49 policy documents parsed into **218 section-aware chunks**
- **Tests**: `tests/unit/test_parsing.py` — 3 passed in 2.33s

---

## Phase 5 — Gemini Flash Extraction, Cache, Budget Breaker & Hallucination Gate (`extraction/`)

- **Built**: `prompts/extraction_prompt.md` (v1.0), `prompts/hallucination_check_prompt.md` (v1.0), `regex_helpers.py`, `llm_client.py` (`google-genai` structured output, content-hash cache, monthly token budget circuit breaker, per-model RPM pacing, 429 `retryDelay`-aware backoff), `extractor.py` (mandatory source quarantine, CDC FY2026 ICD-10 validation, composite confidence)
- **Iterative Fix**: Initial smoke test caught that `gemini-2.5-flash-lite` is retired for new keys → updated verifier default to `gemini-3.5-flash-lite`. Full run hit Free Tier 15 RPM limit → added per-model RPM pacing (`4.3s`) + `retryDelay` backoff.
- **Live Run**: **49/49 policies extracted & audited** (`gemini-2.5-flash` + `gemini-3.5-flash-lite`):
  - **47 auto-approved**, **2 flagged for human review** (genuine semantic catches: `UHC-GEN-012` paraphrased `"stage III/IV"` as `"advanced"`; `HUM-ACU-006` flagged blanket PA vs conditional `"after visit 8"`)
  - **Total tokens**: `101,318` input / `14,110` output (`$0.02081` estimated cost, `1` cache hit on re-run)
- **Tests**: `tests/unit/test_extraction.py` — 4 passed in 2.15s

---

## Phase 6 — Frozen Gold Set, Accuracy Scorer & Review Queue (`validation/`)

- **Built**: `validation/gold_set/LABELING_GUIDELINES.md`, `scripts/build_gold_set.py` → `validation/gold_set/gold_set_v1.json` (15 policies, 5 payers, 12 topics, dual-labeled with adjudication log), `validation/scorer.py`, `validation/review_queue.py`
- **Inter-Rater Agreement (Cohen's κ)**:
  - `coverage_decision`: **0.7692**
  - `prior_auth_required`: **0.8421**
- **Live Gold-Set Evaluation (15/15 records)**:
  - CPT/HCPCS F1: **1.000**
  - ICD-10-CM F1: **1.000**
  - Coverage Decision Accuracy: **1.000**
  - Prior Auth Accuracy: **1.000**
  - Clinical Criteria ROUGE-L (paraphrased): **0.5828**
  - Citation Resolvability Pass Rate: **1.000** (15/15)
  - CI Gate: **PASSED ✅**
- **Tests**: `tests/unit/test_validation.py` — 3 passed in 1.30s

---

## Phase 7 — Normalization & Deterministic Variation Engine (`normalization/`, `variation_engine/`)

- **Built**: `service_mapper.py` (13 canonical services joined to real CMS NCD baselines), `diff_rules.py` (exact, Jaccard set overlap, token cosine), `severity_scorer.py` (weighted 1–5 deterministic scoring), `engine.py` (excludes pending/quarantined records from variation scoring)
- **Live Run**: **70 variation findings** (`35 payer_vs_medicare` + `35 payer_vs_payer`)
- **Top Signal Observed**: `GENETIC_TESTING_NGS` (`CIGNA` vs `CMS_MEDICARE`, **5/5**, `16.92 pts`); `PET_IMAGING_ONCOLOGY` (`UHC` vs `CMS_MEDICARE`, **5/5**, `14.0 pts`); `CARDIAC_REHAB_OUTPATIENT` (`CIGNA` vs `UHC`, **5/5**, `13.81 pts`).
- **Known Analytical Refinement for Next Iteration**: `NCD_220.6.19` specifically covers *NaF-18 PET for bone metastasis*, whereas commercial `UHC-IMG-018` covers broader *FDG oncology PET/CT* (`78815`/`78816`) — splitting `PET_IMAGING_ONCOLOGY` into separate NaF-18 vs FDG canonical keys will further sharpen Medicare-baseline precision.
- **Tests**: `tests/unit/test_normalization_and_variation.py` — 3 passed in 1.33s

---

## Phase 8 — API, Dashboard, Containers, Orchestration & CI

- **Built**:
  - `dashboard/api/main.py` — FastAPI REST backend (`/health`, `/api/overview`, `/api/policies`, `/api/policies/{id}/source`, `/api/services`, `/api/variations`, `/api/review-queue`, `/api/validation-runs`)
  - `dashboard/frontend/app.py` — 5-tab Streamlit dashboard (Executive Overview, Variation Matrix, Policy Explorer & Source Drill-Down, Gold-Set Accuracy & Review Queue, Compliance & Cost Control)
  - Per-stage Dockerfiles (`ingestion`, `parsing`, `extraction`, `validation`, `normalization`, `variation_engine`, `dashboard/api`, `dashboard/frontend`) + `docker-compose.yml` + `docker-compose.prod.yml`
  - `orchestration/dags/full_pipeline_dag.py` — Airflow DAG with per-payer isolation
  - `.github/workflows/ci.yml` — CI lint, tests & gold-set integrity gate
  - `docs/RUNBOOK_ADD_PAYER.md` & `README.md`
- **Full Test Suite (`pytest tests/ -v`)**: **24 passed in 5.17s** (unit + FastAPI smoke + 3-doc E2E integration).

---

## Phase 9 — Pitch Deck, Reference & Audit Guide, Diverse Edge-Case Suite

- **Built**:
  - `docs/pitch_deck/policy_benchmark_pitch.tex` — Self-contained 18-slide midcentury-olive Beamer pitch deck (XeLaTeX / pdfLaTeX compatible; zero external `.sty` dependencies; TikZ architecture diagram, TikZ 5-tab dashboard wireframe, measured latency/cost unit economics, real hallucination catches, gold-set accuracy table, USP comparison, honest gaps & rubric scorecard)
  - `docs/pitch_deck/README_OVERLEAF.md` — 1-minute Overleaf / local TeX compile guide
  - `docs/REFERENCE_AND_AUDIT_GUIDE.md` — Full `.env` readiness checklist, DB/API/Streamlit/external-portal audit instructions, data-source sufficiency matrix, 12 diverse test scenarios, and prioritized optimization roadmap
  - `scripts/audit_snapshot.py` — One-command backend, citation-integrity (`49/49 verified`), review-queue, lineage, and cost audit script
  - `tests/unit/test_diverse_edge_cases.py` — Caught and fixed a real default-arg binding bug in `BaseCrawler.__init__` / `get_crawler(allowlist_path=...)` so config-only 6th payer onboarding works cleanly with any custom YAML path.

