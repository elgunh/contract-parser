# Contract Parser

Local pipeline for parsing confidential contract PDFs, extracting commercial terms with deterministic rules, and anonymizing JSON outputs with Microsoft Presidio.

**No LLM. No outbound network calls in the shipped pipeline.**

This repository contains **source code and synthetic test fixtures only**. Real contracts, LOA templates, and pipeline outputs stay on your machine in gitignored folders.

---

## What it does

```
PDF  →  parse (OpenDataLoader / Java)
     →  OCR (Tesseract on embedded table images)
     →  extract (regex + gazetteer → populated_cells.json)
     →  anonymize (Presidio tokenization → *.anonymized.json)
```

| Stage | Entry point | Output |
|-------|-------------|--------|
| Parse | `run_contract_pipeline.py` or `suggest_gazetteer.py` | `parsed_contract.json`, review markdown |
| Extract | `run_stages.py --extract` | `populated_cells.json`, `unresolved.json` |
| OCR | `run_stages.py --ocr` | `ocr/ocr_blocks.json` |
| Anonymize | `run_stages.py --anonymize` | `*.anonymized.json`, encrypted token map |

Optional **FastAPI** service exposes `/parse`, `/extract`, and `/anonymize` with bearer-token auth.

---

## Prerequisites

- **Python 3.11+**
- **Java 11+** (PDF parsing) — `winget install Microsoft.OpenJDK.17`
- **Tesseract OCR** (embedded table images) — `winget install UB-Mannheim.TesseractOCR`
- **spaCy** English model — installed in setup below

---

## Setup

```powershell
cd contract_pipeline
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m spacy download en_core_web_sm
```

Copy environment template and fill in values:

```powershell
copy .env.example .env
```

| Variable | Required | Purpose |
|----------|----------|---------|
| `ENCRYPTION_KEY` | For anonymize | Fernet key for encrypted token maps |
| `CMFA_BRANDS_PATH` | For extract/anonymize | Brand reference CSV |
| `EL_ENTITIES_PATH` | For extract/anonymize | EL legal-entity JSON |
| `API_KEYS` | For API only | JSON map `user_id → bearer token` |

Generate an encryption key:

```powershell
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

For local testing, point reference paths at bundled fixtures:

```env
CMFA_BRANDS_PATH=reference/cmfa_brands.csv
EL_ENTITIES_PATH=tests/fixtures/reference/el_entities.json
```

---

## CLI usage

Place PDFs in a local folder (e.g. `input/` — gitignored). Run from `contract_pipeline/`:

```powershell
# Parse a PDF
python run_contract_pipeline.py --pdf ..\input\contract.pdf --out output\run_001

# Parse + write review markdown
python suggest_gazetteer.py --pdf ..\input\contract.pdf --out output\run_001

# Deterministic extraction (after parse)
python run_stages.py --extract --in gazetteer_review\contract_001

# OCR embedded images, then extract
python run_stages.py --extract --with-ocr --in gazetteer_review\contract_001

# Anonymize JSON artifacts
python run_stages.py --anonymize --in output\contract_001 --session tests\fixtures\session_context.json

# Full extract + anonymize
python run_stages.py --all --in gazetteer_review\contract_001 --session tests\fixtures\session_context.json
```

### Session context

`session_context.json` drives gazetteer building (customer name, EL entity, territory). Example:

```json
{
  "customer_name": "Example Retailer",
  "customer_code": "EX001",
  "el_entity": "Example EL Entity Ltd",
  "territory": "UK"
}
```

Gazetteer terms are built automatically from session context, reference files, and NER harvest (≥3 occurrences). No manual config editing required.

---

## API (optional)

From the repo root:

```powershell
uvicorn contract_pipeline.api.main:app --reload --port 8000
```

All endpoints require `Authorization: Bearer <token>` (see `API_KEYS` in `.env`).

| Method | Path | Description |
|--------|------|-------------|
| POST | `/parse` | Upload PDF → structured JSON |
| POST | `/extract` | `parsed_contract` → commercial terms |
| POST | `/anonymize` | Tokenize JSON with Presidio |

---

## Tests

```powershell
cd contract_pipeline
python -m pytest tests/ -v
python -m pytest tests/eval_pii/ -v -m eval_pii
```

PII evaluation uses **synthetic fixtures only** and fails if recall on PERSON, ORG, or CUSTOMER drops below 0.99.

---

## Project layout

```
contract_pipeline/
  api/                  FastAPI service
  reference/            Brand reference CSV (production)
  tests/                Unit tests + synthetic PII eval fixtures
  parser.py             PDF → structured JSON
  extract_deterministic.py
  image_ocr.py          Tesseract wrapper
  presidio_service.py   Anonymization
  gazetteer_builder.py  Entity gazetteer from session + NER
  run_contract_pipeline.py
  run_stages.py
  config.py             Synonyms, regex patterns, P&L codes
  requirements.txt
```

Gitignored at runtime: `input/`, `output/`, `maps/`, `logs/`, `gazetteer_review/`.

---

## Security notes

- Pipeline runs **fully offline** after dependencies are installed.
- Bare discount **percentages** are not masked; absolute currency amounts are.
- Token maps are stored encrypted under `maps/` and are not returned by the API by default.
- Audit log (`logs/audit.jsonl`) records metadata only — no raw contract text.

---

## Tuning extraction

Edit `contract_pipeline/config.py`:

- `DISCOUNT_TYPE_SYNONYMS` — table header → discount type
- `PL_LINE_CODES` — LOA P&L line letter codes
- `FREE_TEXT_PATTERNS` — regex for free-text discount clauses
- `GAZETTEER_PROMOTE_MIN_COUNT` — NER auto-promotion threshold (default 3)

---

## Contributing

1. Never commit real contracts, LOA files, customer names, or pipeline outputs.
2. Add tests for new extraction rules using synthetic fixtures under `tests/fixtures/`.
3. Run `pytest tests/` before opening a pull request.
