# Project: Pharmacovigilance Signal Detection Pipeline

**One-line pitch:** A streaming data platform that ingests FDA adverse event reports and clinical trial updates, resolves messy drug names to a canonical vocabulary, and surfaces statistical safety signals.

**Why this project:** It sits at the intersection of data engineering, entity resolution (your research), and healthcare — a real industry vertical. It is not a tutorial project, and no reviewer has seen it before.

---

## Data sources (all free, no API key required)

| Source | Endpoint | Cadence | Why |
|---|---|---|---|
| openFDA FAERS | `https://api.fda.gov/drug/event.json` | Quarterly, ~3mo lag | Millions of real adverse event reports. Messy free-text drug names. |
| openFDA Enforcement | `https://api.fda.gov/drug/enforcement.json` | Weekly-ish | Drug recalls. Good cross-reference signal. |
| ClinicalTrials.gov v2 | `https://clinicaltrials.gov/api/v2/studies` | **Daily** | Your CDC source. Filter on `lastUpdatePostDate`. |
| RxNorm (NIH) | `https://rxnav.nlm.nih.gov/REST/` | Static | Canonical drug vocabulary. This is your entity resolution target. |
| Synthea (optional) | Local generator | On demand | Synthetic FHIR patient records for throughput testing. |

**API notes that will save you hours:**
- openFDA: max `limit=1000` per call. 40 requests/min without a key, 240 with one (free). Get the key.
- ClinicalTrials.gov: use `https://clinicaltrials.gov/api/v2/` — the old `api.clinicaltrials.gov` host is dead and v1 was retired in June 2024.
- ClinicalTrials.gov uses **token pagination**: response contains `nextPageToken`, pass it as `pageToken`. Default `pageSize` is 10 — always set it explicitly, max 1000.
- ClinicalTrials.gov date formats are **inconsistent** (`2024-01-15`, `January 2024`, `January 15, 2024`). You will write a date normalizer. This is a good thing — it's a real bullet.

---

## Architecture

```
                    ┌─────────────────┐
  openFDA FAERS ───▶│                 │
  openFDA Recalls──▶│  Ingestion      │──▶ Kafka / Redpanda
  ClinicalTrials ──▶│  (Python)       │        │
  Synthea FHIR ────▶│                 │        │
                    └─────────────────┘        ▼
                                        ┌──────────────┐
                                        │  Processing  │
                                        │  - normalize │
                                        │  - RxNorm ER │
                                        │  - dedupe    │
                                        └──────┬───────┘
                                               ▼
                                        ┌──────────────┐
                                        │  PostgreSQL  │
                                        │  (+ DuckDB   │
                                        │   for OLAP)  │
                                        └──────┬───────┘
                                               ▼
                                    ┌──────────────────────┐
                                    │  FastAPI + dashboard │
                                    └──────────────────────┘

  All of it: Docker Compose. Deployed: GCP Cloud Run or a single VM.
```

---

## Build in phases — ship each one before starting the next

### Phase 1 — Batch ingestion that works (weekend 1)
- Pull FAERS records for a set of drugs. Handle pagination, rate limits, retries with exponential backoff.
- Land raw JSON in Postgres. Do **not** transform yet — raw layer first.
- Pull ClinicalTrials.gov studies with `lastUpdatePostDate` filter.
- Write the date normalizer.
- **Ship it:** repo + README + `docker compose up` works.

### Phase 2 — Entity resolution (weekend 2) ← your differentiator
- Extract drug names from FAERS `patient.drug[].medicinalproduct`. They're free text and awful.
- Resolve each to an RxNorm concept ID (RxCUI).
- Blocking: don't compare all pairs. Use trigram/prefix blocking to cut the candidate set.
- Scoring: string similarity (Jaro-Winkler, token-set ratio) + a classifier.
- **Measure:** precision, recall, F1 against a hand-labeled sample of ~200 pairs. Also measure candidate-set reduction from blocking (e.g. "reduced comparisons by 99.4%").
- These numbers go straight onto your resume.

### Phase 3 — Streaming (weekend 3)
- Put Kafka or Redpanda between ingestion and processing.
- Generate a synthetic patient/vitals stream with Synthea to drive real load.
- **Measure:** events/sec sustained, p50/p95/p99 processing latency, consumer lag under load.
- Handle backpressure. Handle a dead upstream. Write down what happens — interviewers ask.

### Phase 4 — Signal detection + serving (weekend 4)
- Compute disproportionality metrics: **PRR** (Proportional Reporting Ratio) and **ROR** (Reporting Odds Ratio). These are the actual metrics regulators use.
- Flag drug–reaction pairs above threshold.
- FastAPI endpoints: query signals by drug, by reaction, by date range.
- Small dashboard (Streamlit is fine — do not spend time on CSS).

### Phase 5 — Make it real
- Deploy to GCP. A public URL is worth more than any bullet.
- Add health checks and basic metrics (Prometheus or just structured logs).
- CI: GitHub Actions running your tests.
- Write the README properly: architecture diagram, how to run, what the numbers are.

---

## Instrument these from day one

You cannot retrofit metrics. Log them as you build:

- Records ingested (total, per source)
- Throughput: events/sec sustained
- Latency: p50 / p95 / p99
- Entity resolution: precision, recall, F1
- Blocking reduction ratio
- Distinct drug names → distinct RxCUIs (the dedup ratio)
- Pipeline uptime / successful daily runs

---

## Draft resume bullets (fill in after you build)

**Healthcare Data Pipeline — Drug Safety Signal Detection** | *Python, Kafka, PostgreSQL, Docker, GCP, FastAPI*

- Built a containerized streaming pipeline ingesting [X]M FDA adverse event reports and [X]K clinical trial records, sustaining [X] events/sec at p99 latency of [X]ms.
- Designed an entity resolution system mapping [X]K free-text drug names to RxNorm concepts, achieving [X]% F1 while blocking reduced pairwise comparisons by [X]%.
- Implemented disproportionality analysis (PRR, ROR) to surface drug–reaction safety signals, serving results through a FastAPI service deployed on GCP.
- Engineered incremental change-data-capture against the ClinicalTrials.gov v2 API with token pagination, retry backoff, and schema-drift handling across [X] daily runs.

---

## Scope discipline

The failure mode here is building forever and shipping nothing. Rules:

1. **Phase 1 goes on GitHub before Phase 2 starts.** A working repo beats a perfect plan.
2. **No frontend polish.** Nobody is grading your CSS.
3. **Narrow the drug set.** Pick 20–50 drugs, not all of them. You can widen later.
4. If you're behind schedule, cut Phase 3 (streaming) before cutting Phase 2 (entity resolution). ER is what makes this uniquely yours.
