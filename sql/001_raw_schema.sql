-- Phase 1: raw landing zone.
--
-- Rule for this layer: the API response object is stored verbatim in `payload`.
-- The only other columns are (a) the natural key, needed for idempotent re-runs,
-- (b) a content hash, needed to tell "unchanged" from "revised", and
-- (c) a normalized watermark date, needed for incremental pulls.
-- No business transformation happens here. That is Phase 2.

CREATE SCHEMA IF NOT EXISTS raw;

-- ---------------------------------------------------------------------------
-- Run ledger. Instrumented from day one (see SPEC.md "Instrument these").
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS raw.ingestion_run (
    run_id            BIGSERIAL PRIMARY KEY,
    source            TEXT        NOT NULL,
    started_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at       TIMESTAMPTZ,
    status            TEXT        NOT NULL DEFAULT 'running'
                      CHECK (status IN ('running', 'success', 'partial', 'failed')),
    params            JSONB       NOT NULL DEFAULT '{}'::jsonb,
    pages_fetched     INTEGER     NOT NULL DEFAULT 0,
    http_requests     INTEGER     NOT NULL DEFAULT 0,
    http_retries      INTEGER     NOT NULL DEFAULT 0,
    records_fetched   INTEGER     NOT NULL DEFAULT 0,
    records_inserted  INTEGER     NOT NULL DEFAULT 0,
    records_updated   INTEGER     NOT NULL DEFAULT 0,
    records_unchanged INTEGER     NOT NULL DEFAULT 0,
    error             TEXT
);

CREATE INDEX IF NOT EXISTS ix_ingestion_run_source_started
    ON raw.ingestion_run (source, started_at DESC);

-- ---------------------------------------------------------------------------
-- Incremental watermarks. One row per (source, partition key).
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS raw.source_watermark (
    source         TEXT NOT NULL,
    partition_key  TEXT NOT NULL,
    watermark_date DATE,
    last_run_id    BIGINT REFERENCES raw.ingestion_run (run_id),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (source, partition_key)
);

-- ---------------------------------------------------------------------------
-- openFDA FAERS adverse event reports.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS raw.openfda_drug_event (
    safetyreport_id  TEXT PRIMARY KEY,
    drug_query       TEXT        NOT NULL,
    payload          JSONB       NOT NULL,
    payload_hash     TEXT        NOT NULL,
    receipt_date_raw TEXT,
    receipt_date     DATE,
    ingestion_run_id BIGINT      REFERENCES raw.ingestion_run (run_id),
    first_seen_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_openfda_drug_event_query
    ON raw.openfda_drug_event (drug_query);
CREATE INDEX IF NOT EXISTS ix_openfda_drug_event_receipt_date
    ON raw.openfda_drug_event (receipt_date);
CREATE INDEX IF NOT EXISTS ix_openfda_drug_event_payload
    ON raw.openfda_drug_event USING GIN (payload jsonb_path_ops);

-- ---------------------------------------------------------------------------
-- ClinicalTrials.gov v2 studies.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS raw.clinicaltrials_study (
    nct_id                    TEXT PRIMARY KEY,
    query_term                TEXT        NOT NULL,
    payload                   JSONB       NOT NULL,
    payload_hash              TEXT        NOT NULL,
    last_update_post_date_raw TEXT,
    last_update_post_date     DATE,
    date_precision            TEXT,
    ingestion_run_id          BIGINT      REFERENCES raw.ingestion_run (run_id),
    first_seen_at             TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen_at              TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_ctgov_study_query
    ON raw.clinicaltrials_study (query_term);
CREATE INDEX IF NOT EXISTS ix_ctgov_study_last_update
    ON raw.clinicaltrials_study (last_update_post_date DESC);
CREATE INDEX IF NOT EXISTS ix_ctgov_study_payload
    ON raw.clinicaltrials_study USING GIN (payload jsonb_path_ops);

-- ---------------------------------------------------------------------------
-- Convenience view for the "did it work?" check.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE VIEW raw.ingestion_summary AS
SELECT source,
       count(*)                                   AS runs,
       max(started_at)                            AS last_run_at,
       sum(records_fetched)                       AS records_fetched,
       sum(records_inserted)                      AS records_inserted,
       sum(records_updated)                       AS records_updated,
       sum(http_requests)                         AS http_requests,
       sum(http_retries)                          AS http_retries,
       count(*) FILTER (WHERE status = 'success') AS successful_runs
FROM raw.ingestion_run
GROUP BY source;
