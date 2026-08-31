"""Pull the RxNorm vocabulary from RxNav into Postgres. Complete.

Two HTTP calls for the whole working vocabulary. Re-runnable: concepts are
upserted on rxcui, so a later RxNorm release updates names in place.
"""

from __future__ import annotations

import logging

import psycopg

from ..config import Settings
from ..http import HttpClient
from ..sources.rxnorm import DEFAULT_TERM_TYPES, RxNormClient, extract_concept

log = logging.getLogger(__name__)


def ingest_vocabulary(
    conn: psycopg.Connection,
    settings: Settings,
    term_types: tuple[str, ...] = DEFAULT_TERM_TYPES,
) -> int:
    """Load RxNorm concepts into ``er.rxnorm_concept``. Returns the row count."""
    http = HttpClient(rate_limit_per_min=settings.rxnorm_rate_limit_per_min)
    client = RxNormClient(http)
    total = 0

    try:
        for tty, concepts in client.iter_concepts(term_types):
            rows = []
            for record in concepts:
                parsed = extract_concept(record)
                if parsed:
                    rows.append((parsed[0], parsed[1], tty))
            if not rows:
                continue
            with conn.cursor() as cur:
                cur.executemany(
                    """
                    INSERT INTO er.rxnorm_concept (rxcui, name, tty)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (rxcui) DO UPDATE
                       SET name = EXCLUDED.name, tty = EXCLUDED.tty
                    """,
                    rows,
                )
            conn.commit()
            total += len(rows)
            log.info("rxnorm stored tty=%s rows=%d", tty, len(rows))
    finally:
        http.close()

    log.info("rxnorm vocabulary total=%d", total)
    return total


def load_concepts(
    conn: psycopg.Connection, *, normalized: bool = False
) -> list[tuple[str, str]]:
    """Return ``(rxcui, name)`` pairs for index building.

    With ``normalized=True``, returns the normalized name instead - which is
    what you want for blocking, and which is empty until you have run
    ``normalize-concepts``.
    """
    column = "name_normalized" if normalized else "name"
    sql = f"SELECT rxcui, {column} FROM er.rxnorm_concept"
    if normalized:
        sql += " WHERE name_normalized IS NOT NULL AND name_normalized <> ''"
    return [(r[0], r[1]) for r in conn.execute(sql).fetchall()]


def store_normalized_concepts(
    conn: psycopg.Connection, rows: list[tuple[str, str]]
) -> int:
    """Write normalized names back onto ``er.rxnorm_concept``."""
    if not rows:
        return 0
    with conn.cursor() as cur:
        cur.executemany(
            "UPDATE er.rxnorm_concept SET name_normalized = %s WHERE rxcui = %s",
            [(text, rxcui) for rxcui, text in rows],
        )
    conn.commit()
    return len(rows)
