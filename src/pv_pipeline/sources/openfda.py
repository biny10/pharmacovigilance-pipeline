"""openFDA FAERS adverse event client.

Endpoint: https://api.fda.gov/drug/event.json

Three things about this API that are easy to get wrong:

1. ``limit`` maxes out at 1000 per call.
2. Pagination is offset-based (``skip``), and openFDA refuses ``skip`` above
   25000. There is no cursor. For a drug with more reports than that you must
   partition the query itself - we partition by ``receivedate`` window - rather
   than paging deeper. See :data:`MAX_SKIP`.
3. "No documents matched your search" comes back as **HTTP 404**, not an empty
   result set, so a 404 here is data, not a failure.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from typing import Any

from ..http import HttpClient

log = logging.getLogger(__name__)

BASE_URL = "https://api.fda.gov/drug/event.json"
MAX_LIMIT = 1000
# openFDA rejects skip > 25000; the last usable page therefore starts here.
MAX_SKIP = 25000


@dataclass
class Page:
    """One page of raw records, plus whatever the API told us about the whole set."""

    records: list[dict[str, Any]]
    total_available: int | None = None
    page_number: int = 0


def _quote(term: str) -> str:
    """Wrap a search term so multi-word drug names stay one phrase."""
    return '"' + term.replace('"', "") + '"'


def build_search(drug: str, since: date | None = None) -> str:
    """Search both the free-text product name and the normalized generic name.

    ``medicinalproduct`` is what the reporter typed (messy - that is Phase 2 -
    material), ``openfda.generic_name`` is FDA-normalized and only present when
    FDA managed to resolve it. Taking the union maximizes recall.
    """
    term = _quote(drug)
    clause = f"(patient.drug.medicinalproduct:{term} OR patient.drug.openfda.generic_name:{term})"
    if since is not None:
        clause += f" AND receivedate:[{since:%Y%m%d} TO {date.today():%Y%m%d}]"
    return clause


class OpenFdaClient:
    def __init__(self, http: HttpClient, api_key: str | None = None) -> None:
        self.http = http
        self.api_key = api_key

    def iter_events(
        self,
        drug: str,
        *,
        limit: int = MAX_LIMIT,
        max_records: int | None = None,
        since: date | None = None,
    ) -> Iterator[Page]:
        """Yield pages of adverse event reports for one drug."""
        limit = min(limit, MAX_LIMIT)
        search = build_search(drug, since)
        skip = 0
        page_number = 0
        total: int | None = None

        while True:
            if max_records is not None and skip >= max_records:
                return
            if skip > MAX_SKIP:
                log.warning(
                    "openfda skip cap reached drug=%s skip=%d total=%s - "
                    "narrow the query by date window to go deeper",
                    drug,
                    skip,
                    total,
                )
                return

            page_size = limit
            if max_records is not None:
                page_size = min(page_size, max_records - skip)

            params: dict[str, Any] = {"search": search, "limit": page_size, "skip": skip}
            if self.api_key:
                params["api_key"] = self.api_key

            body = self.http.get_json(BASE_URL, params, none_on_404=True)
            if body is None:
                log.info("openfda no results drug=%s skip=%d", drug, skip)
                return

            records = body.get("results") or []
            total = (body.get("meta") or {}).get("results", {}).get("total", total)
            page_number += 1

            if not records:
                return

            yield Page(records=records, total_available=total, page_number=page_number)

            skip += len(records)
            if total is not None and skip >= total:
                return
            if len(records) < page_size:
                return


def extract_report_id(record: dict[str, Any]) -> str | None:
    """FAERS natural key. Reports are revised over time under the same id."""
    value = record.get("safetyreportid")
    return str(value) if value not in (None, "") else None


def extract_receipt_date(record: dict[str, Any]) -> str | None:
    """Most recent receipt date, falling back to initial receipt (both YYYYMMDD)."""
    for field in ("receiptdate", "receivedate", "transmissiondate"):
        value = record.get(field)
        if value:
            return str(value)
    return None
