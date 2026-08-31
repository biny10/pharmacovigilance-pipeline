"""Ingestion orchestration.

Reads upstream, lands the payload verbatim, records what happened. No business
transformation - that is Phase 2. The only derived values written here are the
natural key, a content hash, and a normalized watermark date, all of which
exist so re-running is cheap and incremental.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from datetime import date
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from . import db
from .config import Settings
from .dates import normalize_date
from .db import RunMetrics
from .http import HttpClient, HttpError
from .sources import clinicaltrials as ct
from .sources import openfda as fda

log = logging.getLogger(__name__)

SOURCE_OPENFDA = "openfda_drug_event"
SOURCE_CTGOV = "clinicaltrials_v2"


def _sync_http_stats(metrics: RunMetrics, http: HttpClient) -> None:
    metrics.http_requests = http.stats.requests
    metrics.http_retries = http.stats.retries


# ---------------------------------------------------------------------------
# openFDA FAERS
# ---------------------------------------------------------------------------
def ingest_openfda(
    conn: psycopg.Connection,
    settings: Settings,
    drugs: Sequence[str],
    *,
    max_records_per_drug: int | None = None,
    since: date | None = None,
) -> RunMetrics:
    max_records_per_drug = max_records_per_drug or settings.max_records_per_drug
    metrics = RunMetrics()
    params = {
        "drugs": list(drugs),
        "max_records_per_drug": max_records_per_drug,
        "since": since.isoformat() if since else None,
        "has_api_key": bool(settings.openfda_api_key),
    }
    run_id = db.start_run(conn, SOURCE_OPENFDA, params)
    log.info(
        "openfda run started run_id=%d drugs=%d rate=%d/min",
        run_id,
        len(drugs),
        settings.effective_openfda_rate,
    )
    started = time.monotonic()

    http = HttpClient(rate_limit_per_min=settings.effective_openfda_rate)
    client = fda.OpenFdaClient(http, api_key=settings.openfda_api_key)

    try:
        for drug in drugs:
            try:
                for page in client.iter_events(
                    drug, max_records=max_records_per_drug, since=since
                ):
                    metrics.pages_fetched += 1
                    metrics.records_fetched += len(page.records)
                    rows = _openfda_rows(page.records, drug, run_id)
                    metrics.merge_upsert(db.upsert_openfda_events(conn, rows))
                    log.info(
                        "openfda page drug=%s page=%d records=%d total_available=%s",
                        drug,
                        page.page_number,
                        len(page.records),
                        page.total_available,
                    )
            except HttpError as exc:
                # One bad drug must not sink the run; the ledger records it.
                message = f"openfda drug={drug}: {exc}"
                log.error("%s", message)
                metrics.errors.append(message)
                continue

            db.set_watermark(conn, SOURCE_OPENFDA, drug, date.today(), run_id)

        status = "partial" if metrics.errors else "success"
    except Exception as exc:  # noqa: BLE001 - recorded, then re-raised
        metrics.errors.append(f"fatal: {exc}")
        _sync_http_stats(metrics, http)
        db.finish_run(conn, run_id, "failed", metrics)
        raise
    finally:
        http.close()

    _sync_http_stats(metrics, http)
    db.finish_run(conn, run_id, status, metrics)
    _log_summary(SOURCE_OPENFDA, run_id, status, metrics, time.monotonic() - started)
    return metrics


def _openfda_rows(
    records: list[dict[str, Any]], drug: str, run_id: int
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for record in records:
        report_id = fda.extract_report_id(record)
        if not report_id:
            log.debug("openfda record without safetyreportid, skipped")
            continue
        raw_date = fda.extract_receipt_date(record)
        parsed = normalize_date(raw_date)
        rows.append(
            {
                "safetyreport_id": report_id,
                "drug_query": drug,
                "payload": Jsonb(record),
                "payload_hash": db.payload_hash(record),
                "receipt_date_raw": raw_date,
                "receipt_date": parsed.value if parsed else None,
                "ingestion_run_id": run_id,
            }
        )
    return rows


# ---------------------------------------------------------------------------
# ClinicalTrials.gov v2
# ---------------------------------------------------------------------------
def ingest_clinicaltrials(
    conn: psycopg.Connection,
    settings: Settings,
    terms: Sequence[str],
    *,
    max_records_per_term: int | None = None,
    updated_since: str | None = None,
) -> RunMetrics:
    max_records_per_term = max_records_per_term or settings.max_records_per_drug
    updated_since = updated_since or settings.ctgov_updated_since
    metrics = RunMetrics()
    params = {
        "terms": list(terms),
        "max_records_per_term": max_records_per_term,
        "updated_since": updated_since,
    }
    run_id = db.start_run(conn, SOURCE_CTGOV, params)
    log.info(
        "ctgov run started run_id=%d terms=%d updated_since=%s",
        run_id,
        len(terms),
        updated_since,
    )
    started = time.monotonic()

    http = HttpClient(rate_limit_per_min=settings.ctgov_rate_limit_per_min)
    client = ct.ClinicalTrialsClient(http)

    try:
        for term in terms:
            newest_seen: date | None = None
            try:
                for page in client.iter_studies(
                    term, updated_since=updated_since, max_records=max_records_per_term
                ):
                    metrics.pages_fetched += 1
                    metrics.records_fetched += len(page.records)
                    rows, newest = _ctgov_rows(page.records, term, run_id)
                    if newest and (newest_seen is None or newest > newest_seen):
                        newest_seen = newest
                    metrics.merge_upsert(db.upsert_ctgov_studies(conn, rows))
                    log.info(
                        "ctgov page term=%s page=%d records=%d total_available=%s",
                        term,
                        page.page_number,
                        len(page.records),
                        page.total_available,
                    )
            except HttpError as exc:
                message = f"ctgov term={term}: {exc}"
                log.error("%s", message)
                metrics.errors.append(message)
                continue

            if newest_seen:
                db.set_watermark(conn, SOURCE_CTGOV, term, newest_seen, run_id)

        status = "partial" if metrics.errors else "success"
    except Exception as exc:  # noqa: BLE001 - recorded, then re-raised
        metrics.errors.append(f"fatal: {exc}")
        _sync_http_stats(metrics, http)
        db.finish_run(conn, run_id, "failed", metrics)
        raise
    finally:
        http.close()

    _sync_http_stats(metrics, http)
    db.finish_run(conn, run_id, status, metrics)
    _log_summary(SOURCE_CTGOV, run_id, status, metrics, time.monotonic() - started)
    return metrics


def _ctgov_rows(
    records: list[dict[str, Any]], term: str, run_id: int
) -> tuple[list[dict[str, Any]], date | None]:
    rows: list[dict[str, Any]] = []
    newest: date | None = None
    unparsed = 0
    for study in records:
        nct_id = ct.extract_nct_id(study)
        if not nct_id:
            log.debug("ctgov study without nctId, skipped")
            continue
        raw_date = ct.extract_last_update_raw(study)
        parsed = normalize_date(raw_date)
        if raw_date and not parsed:
            unparsed += 1
        if parsed and (newest is None or parsed.value > newest):
            newest = parsed.value
        rows.append(
            {
                "nct_id": nct_id,
                "query_term": term,
                "payload": Jsonb(study),
                "payload_hash": db.payload_hash(study),
                "last_update_post_date_raw": raw_date,
                "last_update_post_date": parsed.value if parsed else None,
                "date_precision": parsed.precision if parsed else None,
                "ingestion_run_id": run_id,
            }
        )
    if unparsed:
        # Worth knowing about: it means upstream invented a new date format.
        log.warning("ctgov unparseable dates term=%s count=%d", term, unparsed)
    return rows, newest


def _log_summary(
    source: str, run_id: int, status: str, metrics: RunMetrics, elapsed: float
) -> None:
    rate = metrics.records_fetched / elapsed if elapsed > 0 else 0.0
    log.info(
        "%s run finished run_id=%d status=%s elapsed=%.1fs fetched=%d inserted=%d "
        "updated=%d unchanged=%d pages=%d http=%d retries=%d rate=%.1f rec/s",
        source,
        run_id,
        status,
        elapsed,
        metrics.records_fetched,
        metrics.records_inserted,
        metrics.records_updated,
        metrics.records_unchanged,
        metrics.pages_fetched,
        metrics.http_requests,
        metrics.http_retries,
        rate,
    )
