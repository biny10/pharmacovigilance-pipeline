"""Postgres access for the raw landing zone.

Everything here is idempotent: re-running an ingestion must not duplicate rows
and must be able to tell you whether upstream actually changed. That is what
``payload_hash`` is for.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from .config import SQL_DIR, Settings

log = logging.getLogger(__name__)


def payload_hash(payload: dict[str, Any]) -> str:
    """Stable content hash. Key order must not change the result."""
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


@contextmanager
def connect(
    settings: Settings, *, retries: int = 10, delay: float = 2.0
) -> Iterator[psycopg.Connection]:
    """Connect, retrying briefly so `docker compose up` ordering is not fragile."""
    last: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            with psycopg.connect(settings.dsn, autocommit=False) as conn:
                yield conn
                return
        except psycopg.OperationalError as exc:
            last = exc
            if attempt == retries:
                break
            log.warning(
                "postgres not ready (attempt %d/%d): %s - retrying in %.1fs",
                attempt,
                retries,
                exc,
                delay,
            )
            time.sleep(delay)
    raise RuntimeError(
        f"could not connect to Postgres at {settings.pg_host}:{settings.pg_port}"
    ) from last


def apply_migrations(conn: psycopg.Connection, sql_dir: Path | None = None) -> None:
    """Run every sql/*.sql file in name order. All statements are IF NOT EXISTS."""
    sql_dir = sql_dir or SQL_DIR
    for path in sorted(sql_dir.glob("*.sql")):
        log.info("applying migration %s", path.name)
        conn.execute(path.read_text(encoding="utf-8"))
    conn.commit()


# ---------------------------------------------------------------------------
# Run ledger
# ---------------------------------------------------------------------------
@dataclass
class RunMetrics:
    pages_fetched: int = 0
    http_requests: int = 0
    http_retries: int = 0
    records_fetched: int = 0
    records_inserted: int = 0
    records_updated: int = 0
    records_unchanged: int = 0
    errors: list[str] = field(default_factory=list)

    def merge_upsert(self, result: UpsertResult) -> None:
        self.records_inserted += result.inserted
        self.records_updated += result.updated
        self.records_unchanged += result.unchanged


def start_run(conn: psycopg.Connection, source: str, params: dict[str, Any]) -> int:
    row = conn.execute(
        "INSERT INTO raw.ingestion_run (source, params) VALUES (%s, %s) RETURNING run_id",
        (source, Jsonb(params)),
    ).fetchone()
    conn.commit()
    assert row is not None
    return int(row[0])


def finish_run(
    conn: psycopg.Connection, run_id: int, status: str, metrics: RunMetrics
) -> None:
    conn.execute(
        """
        UPDATE raw.ingestion_run
           SET finished_at = now(), status = %s, pages_fetched = %s, http_requests = %s,
               http_retries = %s, records_fetched = %s, records_inserted = %s,
               records_updated = %s, records_unchanged = %s, error = %s
         WHERE run_id = %s
        """,
        (
            status,
            metrics.pages_fetched,
            metrics.http_requests,
            metrics.http_retries,
            metrics.records_fetched,
            metrics.records_inserted,
            metrics.records_updated,
            metrics.records_unchanged,
            "\n".join(metrics.errors[:20]) or None,
            run_id,
        ),
    )
    conn.commit()


def set_watermark(
    conn: psycopg.Connection, source: str, partition_key: str, watermark, run_id: int
) -> None:
    conn.execute(
        """
        INSERT INTO raw.source_watermark (source, partition_key, watermark_date, last_run_id)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (source, partition_key) DO UPDATE
           SET watermark_date = GREATEST(
                   raw.source_watermark.watermark_date,
                   EXCLUDED.watermark_date
               ),
               last_run_id = EXCLUDED.last_run_id,
               updated_at = now()
        """,
        (source, partition_key, watermark, run_id),
    )
    conn.commit()


def get_watermark(conn: psycopg.Connection, source: str, partition_key: str):
    row = conn.execute(
        "SELECT watermark_date FROM raw.source_watermark WHERE source = %s AND partition_key = %s",
        (source, partition_key),
    ).fetchone()
    return row[0] if row else None


# ---------------------------------------------------------------------------
# Upserts
# ---------------------------------------------------------------------------
@dataclass
class UpsertResult:
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0

    @property
    def total(self) -> int:
        return self.inserted + self.updated + self.unchanged


def _upsert(
    conn: psycopg.Connection,
    *,
    table: str,
    key_column: str,
    columns: Sequence[str],
    rows: Sequence[dict[str, Any]],
) -> UpsertResult:
    """Insert new rows, update changed rows, touch unchanged rows.

    ``rows`` must carry every name in ``columns`` plus ``payload_hash``.
    Splitting by hash is what lets the run ledger distinguish "upstream revised
    this report" from "we saw it again" - the whole point of a raw layer.
    """
    result = UpsertResult()
    if not rows:
        return result

    # Last write wins within a batch: upstream can repeat a key across pages.
    deduped: dict[str, dict[str, Any]] = {str(r[key_column]): r for r in rows}
    keys = list(deduped)

    table_ident = sql.SQL(".").join(sql.Identifier(p) for p in table.split("."))
    existing = {
        str(k): h
        for k, h in conn.execute(
            sql.SQL("SELECT {key}, payload_hash FROM {table} WHERE {key} = ANY(%s)").format(
                key=sql.Identifier(key_column), table=table_ident
            ),
            (keys,),
        ).fetchall()
    }

    changed: list[dict[str, Any]] = []
    unchanged_keys: list[str] = []
    for key, row in deduped.items():
        prior = existing.get(key)
        if prior is None:
            result.inserted += 1
            changed.append(row)
        elif prior != row["payload_hash"]:
            result.updated += 1
            changed.append(row)
        else:
            result.unchanged += 1
            unchanged_keys.append(key)

    if changed:
        col_idents = sql.SQL(", ").join(sql.Identifier(c) for c in columns)
        placeholders = sql.SQL(", ").join(
            sql.SQL("({})").format(sql.SQL(", ").join(sql.Placeholder() * len(columns)))
            for _ in changed
        )
        updates = sql.SQL(", ").join(
            sql.SQL("{c} = EXCLUDED.{c}").format(c=sql.Identifier(c))
            for c in columns
            if c != key_column
        )
        statement = sql.SQL(
            "INSERT INTO {table} ({cols}) VALUES {vals} "
            "ON CONFLICT ({key}) DO UPDATE SET {updates}, last_seen_at = now()"
        ).format(
            table=table_ident,
            cols=col_idents,
            vals=placeholders,
            key=sql.Identifier(key_column),
            updates=updates,
        )
        flat: list[Any] = []
        for row in changed:
            flat.extend(row[c] for c in columns)
        conn.execute(statement, flat)

    if unchanged_keys:
        conn.execute(
            sql.SQL("UPDATE {table} SET last_seen_at = now() WHERE {key} = ANY(%s)").format(
                table=table_ident, key=sql.Identifier(key_column)
            ),
            (unchanged_keys,),
        )

    conn.commit()
    return result


OPENFDA_COLUMNS = (
    "safetyreport_id",
    "drug_query",
    "payload",
    "payload_hash",
    "receipt_date_raw",
    "receipt_date",
    "ingestion_run_id",
)

CTGOV_COLUMNS = (
    "nct_id",
    "query_term",
    "payload",
    "payload_hash",
    "last_update_post_date_raw",
    "last_update_post_date",
    "date_precision",
    "ingestion_run_id",
)


def upsert_openfda_events(
    conn: psycopg.Connection, rows: Iterable[dict[str, Any]]
) -> UpsertResult:
    return _upsert(
        conn,
        table="raw.openfda_drug_event",
        key_column="safetyreport_id",
        columns=OPENFDA_COLUMNS,
        rows=list(rows),
    )


def upsert_ctgov_studies(
    conn: psycopg.Connection, rows: Iterable[dict[str, Any]]
) -> UpsertResult:
    return _upsert(
        conn,
        table="raw.clinicaltrials_study",
        key_column="nct_id",
        columns=CTGOV_COLUMNS,
        rows=list(rows),
    )
