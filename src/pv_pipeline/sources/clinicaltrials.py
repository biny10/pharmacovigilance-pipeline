"""ClinicalTrials.gov v2 studies client.

Endpoint: https://clinicaltrials.gov/api/v2/studies

Notes that cost real time to discover:

* v1 and the ``api.clinicaltrials.gov`` host are both retired (June 2024).
  Only ``clinicaltrials.gov/api/v2`` works.
* Pagination is by **opaque token**, not offset: the response carries
  ``nextPageToken``, which you send back as ``pageToken``. When the field is
  absent you are done. Do not try to compute it.
* ``pageSize`` defaults to 10. Always set it. Max is 1000.
* Incremental pulls use the advanced filter grammar:
  ``AREA[LastUpdatePostDate]RANGE[2024-01-01,MAX]``.
* Dates inside the payload are not consistently formatted, which is why
  :mod:`pv_pipeline.dates` exists.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from datetime import date
from typing import Any

from ..http import HttpClient
from .openfda import Page

log = logging.getLogger(__name__)

BASE_URL = "https://clinicaltrials.gov/api/v2/studies"
MAX_PAGE_SIZE = 1000


def build_last_update_filter(since: date | str) -> str:
    """Advanced-filter expression restricting to studies updated on/after ``since``."""
    if isinstance(since, date):
        since = since.isoformat()
    return f"AREA[LastUpdatePostDate]RANGE[{since},MAX]"


class ClinicalTrialsClient:
    def __init__(self, http: HttpClient) -> None:
        self.http = http

    def iter_studies(
        self,
        term: str,
        *,
        updated_since: date | str | None = None,
        page_size: int = MAX_PAGE_SIZE,
        max_records: int | None = None,
    ) -> Iterator[Page]:
        """Yield pages of studies matching an intervention term."""
        page_size = min(page_size, MAX_PAGE_SIZE)
        params: dict[str, Any] = {
            "query.intr": term,
            "pageSize": page_size,
            "countTotal": "true",
        }
        if updated_since is not None:
            params["filter.advanced"] = build_last_update_filter(updated_since)

        token: str | None = None
        fetched = 0
        page_number = 0
        total: int | None = None

        while True:
            if max_records is not None and fetched >= max_records:
                return

            request_params = dict(params)
            if max_records is not None:
                request_params["pageSize"] = min(page_size, max_records - fetched)
            if token:
                request_params["pageToken"] = token

            body = self.http.get_json(BASE_URL, request_params)
            if body is None:
                return

            studies = body.get("studies") or []
            total = body.get("totalCount", total)
            page_number += 1

            if not studies:
                return

            yield Page(records=studies, total_available=total, page_number=page_number)
            fetched += len(studies)

            token = body.get("nextPageToken")
            if not token:
                return


def extract_nct_id(study: dict[str, Any]) -> str | None:
    """Natural key: NCT number from the identification module."""
    ident = (study.get("protocolSection") or {}).get("identificationModule") or {}
    value = ident.get("nctId")
    return str(value) if value else None


def extract_last_update_raw(study: dict[str, Any]) -> str | None:
    """Raw ``lastUpdatePostDate`` string - format varies, normalize downstream."""
    status = (study.get("protocolSection") or {}).get("statusModule") or {}
    struct = status.get("lastUpdatePostDateStruct") or {}
    value = struct.get("date") or status.get("lastUpdateSubmitDate")
    return str(value) if value else None
