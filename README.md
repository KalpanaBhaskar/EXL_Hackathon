# Payer Policy Benchmarking Pipeline

A systematic, auditable, re-runnable 6-stage pipeline that ingests **live CMS Medicare Coverage Database policies** (`api.coverage.cms.gov`) and **FY2026 CDC ICD-10-CM codes** (`ftp.cdc.gov`), extracts structured policy rules using **Google Gemini Flash** (`gemini-2.5-flash` + `gemini-3.5-flash-lite` verification gate), validates accuracy against a **frozen dual-labeled gold set**, normalizes services to a Medicare baseline, and surfaces deterministic payer-vs-Medicare and payer-vs-payer variations in an interactive **FastAPI + Streamlit** dashboard.

---

## Architecture

```
Crawl & Ingest  →  Parse & Chunk  →  Gemini Flash Extract + Hallucination Gate
→  Validate & Score (Gold Set)  →  Normalize to CMS Baseline  →  Variation Engine & Dashboard
```

| Stage | Module | Key Capabilities |
|---|---|---|
| **Reference Data** | `normalization/reference_data/` | Real **98,186 FY2026 ICD-10-CM** codes from CDC FTP; real **345 NCDs + 935 LCDs** from CMS Coverage API; HCPCS/CPT-number-only & NCCI PTP edits |
| **Ingestion & Storage** | `ingestion/` | `robots.txt` + allow-list (`allowed_sources.yaml`), per-domain rate limiting, SHA-256 deduplication, `superseded_by` version chaining |
| **Parsing & Chunking** | `parsing/` | `lxml` HTML parser (boilerplate stripping + tables), `PyMuPDF` + `pdfplumber` PDF parser, Tesseract OCR fallback, section-aware chunking with offsets & SHA-256 `excerpt_hash` |
| **LLM Extraction & Gate** | `extraction/` | `google-genai` structured JSON (`gemini-2.5-flash`), second-pass hallucination gate (`gemini-3.5-flash-lite`), content-hash LLM cache, monthly token budget circuit breaker, regex cross-check, FY2026 ICD-10 validation, mandatory source quarantine |
| **Validation & Trust** | `validation/` | Frozen 15-policy gold set (`gold_set_v1.json`), dual-labeler Cohen's κ, field-level P/R/F1 & ROUGE-L, binary citation resolvability, CI regression gate, human review queue |
| **Normalization & Variation** | `normalization/`, `variation_engine/` | Canonical service key crosswalk to CMS NCD baselines, deterministic field diffs (exact, Jaccard overlap, token cosine), weighted severity score **1–5** |
| **API & Dashboard** | `dashboard/` | FastAPI REST backend (`:8000`) + 5-tab Streamlit dashboard (`:8501`) with source traceability drill-down |
| **Infra & Orchestration** | `orchestration/`, `docker-compose.yml`, `.github/` | Per-stage Dockerfiles, Compose dev/prod configs, Airflow DAG with per-payer isolation, GitHub Actions CI |

---

## Live Public Data Lineage & Compliance

- **Live CMS Coverage API** (`https://api.coverage.cms.gov/`): Real Medicare NCDs (12 full policy records + 345 catalog entries) and 935 final LCDs. Bearer license-agreement token acquired automatically for protected endpoints.
- **Live CDC/NCHS FY2026 ICD-10-CM** (`https://ftp.cdc.gov/pub/Health_Statistics/NCHS/Publications/ICD10CM/2026/`): 98,186 official public-domain codes (billable flag + short/long descriptions).
- **Commercial Payers** (`UHC`, `AETNA`, `CIGNA`, `ANTHEM`, `HUMANA`): Public-summary benchmark fixtures transparently tagged `source_type="benchmark_fixture"` to respect commercial WAFs and rate limits while enabling full end-to-end benchmarking across 5 payers × 13 topics.
- **IP Guardrails**: Never stores AMA CPT long descriptions or InterQual/MCG criteria verbatim — code numbers only, paraphrased summaries, and SHA-256 `excerpt_hash`.

---

## Quickstart

```bash
# 1. Configure environment (GEMINI_API_KEY required for live extraction)
cp .env.example .env

# 2. Load live CDC FY2026 ICD-10-CM + CMS NCD/LCD catalog + HCPCS/NCCI
python -m normalization.reference_data.load_icd10
python -m normalization.reference_data.load_ncd_lcd
python -m normalization.reference_data.load_hcpcs
python -m normalization.reference_data.load_ncci

# 3. Generate commercial payer fixtures & frozen gold set (already committed)
python -m scripts.generate_benchmark_fixtures
python -m scripts.build_gold_set

# 4. Run full 6-stage pipeline end-to-end
python -m scripts.run_pipeline

# 5. Run tests
pytest tests/ -v

# 6. Launch Dashboard & API
uvicorn dashboard.api.main:app --reload --port 8000
streamlit run dashboard/frontend/app.py --server.port 8501
```

Or run the containerized stack:
```bash
docker compose up --build
```

---

## Documentation

- [BUILD_LOG.md](BUILD_LOG.md) — Chronological engineering log of every module, live verification, and metric.
- [docs/RUNBOOK_ADD_PAYER.md](docs/RUNBOOK_ADD_PAYER.md) — Config-only procedure to onboard a 6th payer.
- [validation/gold_set/LABELING_GUIDELINES.md](validation/gold_set/LABELING_GUIDELINES.md) — Dual-labeling, Cohen's κ, and adjudication protocol.
- [extraction/schema.json](extraction/schema.json) — Frozen JSON Schema Draft 2020-12 contract.
