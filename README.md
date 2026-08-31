# Pharmacovigilance Signal Detection Pipeline

Ingests FDA adverse event reports and ClinicalTrials.gov study updates, lands
them raw in Postgres, and (in later phases) resolves messy free-text drug names
to RxNorm and computes disproportionality safety signals.

**Status: Phase 1 — batch ingestion.** The raw layer works, is idempotent, and
is instrumented. Nothing is transformed yet, by design.

---

## What Phase 1 does

```
  openFDA FAERS  ──┐
  (drug/event)     │      ┌──────────────────────┐      ┌──────────────────┐
                   ├─────▶│  Ingestion (Python)  │─────▶│    PostgreSQL    │
  ClinicalTrials   │      │  • pagination        │      │  schema: raw     │
  .gov v2 studies ─┘      │  • rate limiting     │      │  • payload JSONB │
                          │  • retry w/ backoff  │      │  • run ledger    │
                          │  • date normalizer   │      │  • watermarks    │
                          └──────────────────────┘      └──────────────────┘
```

Records land as **verbatim JSONB**. The only columns beside the payload are the
natural key (for idempotent re-runs), a SHA-256 content hash (to tell "upstream
revised this report" from "we saw it again"), and a normalized watermark date
(for incremental pulls). Normalization, entity resolution, and metrics are
Phase 2+.

---

## Quick start

```bash
cp .env.example .env
docker compose up --build
```

That starts Postgres, applies the schema, pulls up to 200 records per drug from
both sources for the 30-drug watchlist in [`config/drugs.txt`](config/drugs.txt),
and prints a summary. Re-running is safe — the second run reports rows as
`unchanged` rather than inserting duplicates.

A larger pull, against the already-running database:

```bash
docker compose run --rm ingest ingest --source all --limit 1000
```

Inspect what landed:

```bash
docker compose run --rm ingest stats
```

### Running the ingester on the host instead

```bash
docker compose up -d postgres
python -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
PYTHONPATH=src .venv/bin/python -m pv_pipeline ingest --limit 100
```

On Windows PowerShell, use `.venv\Scripts\python.exe` and set `$env:PYTHONPATH="src"`.

---

## CLI

| Command | What it does |
|---|---|
| `python -m pv_pipeline init-db` | Create the `raw` schema. Idempotent. |
| `python -m pv_pipeline ingest` | Pull upstream into the raw layer. |
| `python -m pv_pipeline stats` | Row counts, run ledger, distinct drug-name count. |

`ingest` flags:

- `--source {all,openfda,ctgov}` — which upstream to pull.
- `--drugs "atorvastatin,warfarin"` — override the watchlist for one run.
- `--limit N` — max records per drug, per source.
- `--faers-since YYYY-MM-DD` — restrict FAERS by `receivedate`.
- `--ctgov-since YYYY-MM-DD` — restrict studies by `lastUpdatePostDate`.

Exit code is `1` if any drug failed, so a scheduler notices. The run ledger
holds the reason.

---

## Configuration

Everything is environment-driven; see [`.env.example`](.env.example).

| Variable | Default | Notes |
|---|---|---|
| `OPENFDA_API_KEY` | *(empty)* | Optional. Raises the budget from 40 to 240 req/min. [Free.](https://open.fda.gov/apis/authentication/) |
| `OPENFDA_RATE_LIMIT_PER_MIN` | `40` | Clamped to what the key entitles you to. |
| `CTGOV_RATE_LIMIT_PER_MIN` | `60` | No key needed; this is politeness. |
| `CTGOV_UPDATED_SINCE` | `2024-01-01` | Incremental floor for study pulls. |
| `MAX_RECORDS_PER_DRUG` | `1000` | Keeps a dev run cheap. |

---

## What the upstreams actually do

Discovered the hard way; encoded in the source and the tests.

**openFDA (`api.fda.gov/drug/event.json`)**

- `limit` maxes at 1000.
- Pagination is offset-based (`skip`) and **openFDA rejects `skip > 25000`**.
  There is no cursor. Past that depth you must partition the query itself —
  `--faers-since` exists for exactly this. The client stops at the cap rather
  than earning a 400.
- A search matching nothing returns **HTTP 404**, not an empty list. A 404 here
  is data, not an error.
- Searching `patient.drug.medicinalproduct` alone under-recalls; the client
  unions it with `patient.drug.openfda.generic_name`.

**ClinicalTrials.gov v2 (`clinicaltrials.gov/api/v2/studies`)**

- v1 and the `api.clinicaltrials.gov` host are both retired (June 2024).
- Pagination is by **opaque token**: `nextPageToken` in, `pageToken` out. Absent
  token means done.
- `pageSize` defaults to **10**. Always set it. Max 1000.
- Incremental filtering uses the advanced grammar:
  `AREA[LastUpdatePostDate]RANGE[2024-01-01,MAX]`.

### The date normalizer

Upstream date formats are not consistent, even within one field. `2024-01-15`,
`2024-01`, `January 2024`, `January 15, 2024`, `15 January 2024`, and FAERS
`20240115` / `202401` all appear. [`dates.py`](src/pv_pipeline/dates.py) parses
each to a real `date` **plus an explicit precision** (`day` / `month` / `year`),
so a month-precision value anchored to the 1st is never mistaken for a real
1st-of-the-month.

It deliberately **refuses** ambiguous input rather than guessing: `03/04/2024`
could be March 4 or April 3, and silently picking one is a bug that surfaces
months later. Unparseable dates are counted and logged — that count is the
alarm that upstream invented a new format.

### Rate limits and retries

Two layers, in [`http.py`](src/pv_pipeline/http.py):

1. A sliding-window limiter keeps us under the documented budget before we ever
   send a request.
2. Exponential backoff with **full jitter** on 408/425/429/5xx and transport
   errors. `Retry-After` wins when the server sends one, capped so a hostile
   header cannot park the process. Other 4xx are **not** retried — a malformed
   query does not improve on the fifth ask.

Per-drug failures are isolated: one bad term does not sink the run, and the
ledger records why it failed.

---

## Schema

`raw.openfda_drug_event` and `raw.clinicaltrials_study` hold the payloads, both
with GIN indexes for `jsonb_path_ops` querying.

`raw.ingestion_run` is the ledger — one row per run, recording pages fetched,
HTTP requests, retries, and records inserted / updated / unchanged. `SPEC.md`
says instrument from day one, and these are the counters Phase 3 and 4 will
report against. `raw.ingestion_summary` rolls it up.

`raw.source_watermark` tracks the newest `lastUpdatePostDate` seen per term, so
subsequent runs can pull only what changed.

Sample the raw layer directly:

```bash
docker compose exec postgres psql -U pv -d pharmacovigilance -c "SELECT payload -> 'patient' -> 'drug' -> 0 ->> 'medicinalproduct' AS reported_name, count(*) FROM raw.openfda_drug_event GROUP BY 1 ORDER BY 2 DESC LIMIT 20;"
```

That list of reported names — inconsistent casing, salt forms, dosages, brand
and generic mixed — is the Phase 2 entity resolution input.

---

## Tests

```bash
.venv/bin/python -m pytest
```

64 tests, no network and no database required: HTTP is stubbed with `responses`,
and the pagination, backoff, rate-limit, and date-parsing behaviors are asserted
directly. Ingestion is covered end-to-end by actually running it.

```bash
.venv/bin/python -m ruff check .
```

---

## Layout

```
config/drugs.txt              30-drug watchlist (narrow on purpose)
sql/001_raw_schema.sql        raw schema, all IF NOT EXISTS
src/pv_pipeline/
  config.py                   env-driven settings
  http.py                     rate limiter + retry/backoff client
  dates.py                    the date normalizer
  db.py                       connection, migrations, hash-aware upserts
  ingest.py                   orchestration + run ledger
  cli.py                      argparse entrypoint
  sources/openfda.py          FAERS: offset pagination, skip cap, 404-as-empty
  sources/clinicaltrials.py   CTGov v2: token pagination, advanced filter
tests/                        64 tests
```

---

## Roadmap

Phases are shipped one at a time — see [`SPEC.md`](SPEC.md).

- [x] **Phase 1** — batch ingestion, raw layer, `docker compose up` works
- [ ] **Phase 2** — entity resolution: free-text drug names → RxCUI, with
      trigram blocking and precision/recall/F1 against a labeled sample
- [ ] **Phase 3** — streaming via Kafka/Redpanda, throughput and latency numbers
- [ ] **Phase 4** — PRR / ROR disproportionality metrics, FastAPI + dashboard
- [ ] **Phase 5** — deploy, health checks, CI

## Data sources

All public, no key required. openFDA data is FDA-provided and carries the usual
caveat: an adverse event report is not evidence of causation.

- [openFDA drug/event](https://open.fda.gov/apis/drug/event/)
- [ClinicalTrials.gov API v2](https://clinicaltrials.gov/data-api/api)
