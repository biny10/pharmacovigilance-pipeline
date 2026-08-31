"""Lift distinct drug mentions out of the raw FAERS payloads. Complete.

This runs entirely inside Postgres. Nothing here re-reads the openFDA API,
because the raw layer already holds every payload verbatim - which is the
whole reason Phase 1 stored them that way.
"""

from __future__ import annotations

import logging

import psycopg

log = logging.getLogger(__name__)

# `openfda.rxcui` is an array; element 0 is enough for a silver label.
# mode() picks the most common non-null value when a surface form was
# annotated inconsistently across reports, which does happen.
EXTRACT_SQL = """
WITH mention AS (
    SELECT btrim(d ->> 'medicinalproduct')      AS raw_text,
           d -> 'openfda' -> 'rxcui' ->> 0      AS rxcui
      FROM raw.openfda_drug_event,
           LATERAL jsonb_array_elements(payload -> 'patient' -> 'drug') AS d
     WHERE d ->> 'medicinalproduct' IS NOT NULL
       AND btrim(d ->> 'medicinalproduct') <> ''
)
INSERT INTO er.mention (raw_text, occurrences, fda_rxcui)
SELECT raw_text,
       count(*),
       mode() WITHIN GROUP (ORDER BY rxcui)
  FROM mention
 GROUP BY raw_text
ON CONFLICT (raw_text) DO UPDATE
   SET occurrences = EXCLUDED.occurrences,
       fda_rxcui   = COALESCE(EXCLUDED.fda_rxcui, er.mention.fda_rxcui)
"""


def extract_mentions(conn: psycopg.Connection) -> int:
    """Populate ``er.mention`` from the raw layer. Idempotent."""
    with conn.cursor() as cur:
        cur.execute(EXTRACT_SQL)
    conn.commit()

    row = conn.execute("SELECT count(*) FROM er.mention").fetchone()
    total = int(row[0]) if row else 0

    stats = conn.execute(
        """
        SELECT count(*) FILTER (WHERE fda_rxcui IS NOT NULL), sum(occurrences)
          FROM er.mention
        """
    ).fetchone()
    log.info(
        "mentions extracted distinct=%d fda_annotated=%s occurrences=%s",
        total,
        stats[0] if stats else 0,
        stats[1] if stats else 0,
    )
    return total


def load_mentions(
    conn: psycopg.Connection, *, only_unnormalized: bool = False
) -> list[tuple[int, str]]:
    """Return ``(mention_id, raw_text)`` for every mention."""
    sql = "SELECT mention_id, raw_text FROM er.mention"
    if only_unnormalized:
        sql += " WHERE normalized_text IS NULL"
    sql += " ORDER BY occurrences DESC, mention_id"
    return [(int(r[0]), r[1]) for r in conn.execute(sql).fetchall()]


def store_normalized(
    conn: psycopg.Connection, rows: list[tuple[int, str]]
) -> int:
    """Write normalized text back onto ``er.mention``."""
    if not rows:
        return 0
    with conn.cursor() as cur:
        cur.executemany(
            "UPDATE er.mention SET normalized_text = %s WHERE mention_id = %s",
            [(text, mention_id) for mention_id, text in rows],
        )
    conn.commit()
    return len(rows)


def silver_labels(conn: psycopg.Connection) -> dict[int, str | None]:
    """openFDA's own rxcui annotations, as an evaluation set.

    Cheap and plentiful, but it is a *silver* standard: FDA's mapping is itself
    imperfect, and it only covers surface forms FDA could tie to a labeled
    product. Never report a headline F1 measured only against this without
    saying so - hand-label a sample from the unannotated tail as well, where
    the genuinely hard cases live.
    """
    rows = conn.execute(
        "SELECT mention_id, fda_rxcui FROM er.mention WHERE fda_rxcui IS NOT NULL"
    ).fetchall()
    return {int(r[0]): r[1] for r in rows}
