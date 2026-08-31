-- Phase 2: entity resolution.
--
-- The raw layer stays untouched. Everything here is derived, and every table
-- can be dropped and rebuilt from raw + RxNav without re-downloading FAERS.
-- That is the payoff of Phase 1 having stored payloads verbatim.

CREATE SCHEMA IF NOT EXISTS er;

-- Trigram similarity, for blocking. Ships with postgres:16-alpine.
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- ---------------------------------------------------------------------------
-- The resolution target: RxNorm concepts pulled from RxNav.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS er.rxnorm_concept (
    rxcui           TEXT PRIMARY KEY,
    name            TEXT        NOT NULL,
    tty             TEXT        NOT NULL,   -- IN = ingredient, BN = brand name
    name_normalized TEXT,                   -- filled by your normalizer
    ingested_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_rxnorm_concept_tty ON er.rxnorm_concept (tty);
CREATE INDEX IF NOT EXISTS ix_rxnorm_concept_name_trgm
    ON er.rxnorm_concept USING GIN (name gin_trgm_ops);
CREATE INDEX IF NOT EXISTS ix_rxnorm_concept_norm_trgm
    ON er.rxnorm_concept USING GIN (name_normalized gin_trgm_ops);

-- ---------------------------------------------------------------------------
-- The input: distinct free-text drug names lifted out of the FAERS payloads.
--
-- `fda_rxcui` is openFDA's own annotation where it exists. It covers about a
-- quarter of distinct names, which makes it two useful things at once: a
-- silver-standard evaluation set, and the baseline your resolver has to beat.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS er.mention (
    mention_id      BIGSERIAL PRIMARY KEY,
    raw_text        TEXT        NOT NULL UNIQUE,
    occurrences     INTEGER     NOT NULL DEFAULT 0,
    fda_rxcui       TEXT,
    normalized_text TEXT,                   -- filled by your normalizer
    extracted_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_mention_fda_rxcui ON er.mention (fda_rxcui);
CREATE INDEX IF NOT EXISTS ix_mention_occurrences ON er.mention (occurrences DESC);
CREATE INDEX IF NOT EXISTS ix_mention_norm_trgm
    ON er.mention USING GIN (normalized_text gin_trgm_ops);

-- ---------------------------------------------------------------------------
-- Blocking output: the pairs that survived and are worth scoring.
-- The row count here, against 6005 x 19786 = 118.8M, is your reduction ratio.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS er.candidate (
    mention_id BIGINT NOT NULL REFERENCES er.mention (mention_id) ON DELETE CASCADE,
    rxcui      TEXT   NOT NULL REFERENCES er.rxnorm_concept (rxcui) ON DELETE CASCADE,
    block_key  TEXT,
    PRIMARY KEY (mention_id, rxcui)
);

-- ---------------------------------------------------------------------------
-- Scored decisions. One winning concept per mention, with the feature vector
-- kept so a decision can be explained after the fact.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS er.match (
    mention_id BIGINT PRIMARY KEY REFERENCES er.mention (mention_id) ON DELETE CASCADE,
    rxcui      TEXT             REFERENCES er.rxnorm_concept (rxcui) ON DELETE SET NULL,
    score      DOUBLE PRECISION,
    features   JSONB,
    run_id     BIGINT,
    decided_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- Ground truth. `source` distinguishes cheap silver labels from the hand-made
-- ones - never report a number without saying which you measured against.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS er.eval_label (
    mention_id BIGINT NOT NULL REFERENCES er.mention (mention_id) ON DELETE CASCADE,
    rxcui      TEXT,
    is_match   BOOLEAN NOT NULL,
    source     TEXT    NOT NULL CHECK (source IN ('fda_silver', 'hand')),
    note       TEXT,
    labeled_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (mention_id, source)
);

-- ---------------------------------------------------------------------------
-- Run ledger, same idea as raw.ingestion_run. Every metric you will quote on a
-- resume comes out of this table, so it records the knobs as well as results.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS er.resolution_run (
    run_id           BIGSERIAL PRIMARY KEY,
    started_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at      TIMESTAMPTZ,
    status           TEXT        NOT NULL DEFAULT 'running'
                     CHECK (status IN ('running', 'success', 'failed')),
    params           JSONB       NOT NULL DEFAULT '{}'::jsonb,
    mentions         INTEGER     NOT NULL DEFAULT 0,
    concepts         INTEGER     NOT NULL DEFAULT 0,
    candidate_pairs  BIGINT      NOT NULL DEFAULT 0,
    full_pairs       BIGINT      NOT NULL DEFAULT 0,
    reduction_ratio  DOUBLE PRECISION,
    matched          INTEGER     NOT NULL DEFAULT 0,
    precision        DOUBLE PRECISION,
    recall           DOUBLE PRECISION,
    f1               DOUBLE PRECISION,
    error            TEXT
);

CREATE OR REPLACE VIEW er.coverage AS
SELECT count(*)                                            AS distinct_mentions,
       count(*) FILTER (WHERE fda_rxcui IS NOT NULL)       AS fda_resolved,
       count(*) FILTER (WHERE normalized_text IS NOT NULL) AS normalized,
       sum(occurrences)                                    AS total_occurrences
FROM er.mention;
