"""Date normalizer.

Both upstream sources are inconsistent about dates:

* ClinicalTrials.gov v2 mixes ``2024-01-15``, ``2024-01``, ``January 2024``
  and ``January 15, 2024`` in the *same* field across studies.
* openFDA FAERS uses ``YYYYMMDD`` integers-as-strings, and older reports
  degrade to ``YYYYMM`` or ``YYYY``.

We parse to a real ``date`` plus an explicit precision, rather than guessing.
A month-precision value is anchored to the first of the month, a year-precision
value to January 1 — but the caller can always tell that happened by reading
``precision``, and the original string is kept in the raw table alongside.

Deliberately hand-rolled instead of dateutil: the accepted set of formats is
part of the contract here, and a fuzzy parser silently accepting garbage is
worse than a ``None`` we can count.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Literal

Precision = Literal["day", "month", "year"]

MONTHS: dict[str, int] = {
    "january": 1, "jan": 1,
    "february": 2, "feb": 2,
    "march": 3, "mar": 3,
    "april": 4, "apr": 4,
    "may": 5,
    "june": 6, "jun": 6,
    "july": 7, "jul": 7,
    "august": 8, "aug": 8,
    "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10,
    "november": 11, "nov": 11,
    "december": 12, "dec": 12,
}

_MONTH_ALT = "|".join(sorted(MONTHS, key=len, reverse=True))

# 2024-01-15 | 2024/01/15 | 2024-1-5
_ISO_DAY = re.compile(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})$")
# 2024-01 | 2024/01
_ISO_MONTH = re.compile(r"^(\d{4})[-/](\d{1,2})$")
# 20240115 (FAERS)
_COMPACT_DAY = re.compile(r"^(\d{4})(\d{2})(\d{2})$")
# 202401 (FAERS, degraded)
_COMPACT_MONTH = re.compile(r"^(\d{4})(\d{2})$")
# 2024
_YEAR_ONLY = re.compile(r"^(\d{4})$")
# January 15, 2024 | Jan 15 2024
_NAME_DAY_YEAR = re.compile(
    rf"^({_MONTH_ALT})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})$", re.IGNORECASE
)
# 15 January 2024
_DAY_NAME_YEAR = re.compile(
    rf"^(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTH_ALT})\.?,?\s+(\d{{4}})$", re.IGNORECASE
)
# January 2024
_NAME_YEAR = re.compile(rf"^({_MONTH_ALT})\.?,?\s+(\d{{4}})$", re.IGNORECASE)

MIN_YEAR, MAX_YEAR = 1900, 2100


@dataclass(frozen=True)
class NormalizedDate:
    value: date
    precision: Precision
    raw: str

    @property
    def is_exact(self) -> bool:
        return self.precision == "day"


def _build(
    year: int, month: int, day: int, precision: Precision, raw: str
) -> NormalizedDate | None:
    if not MIN_YEAR <= year <= MAX_YEAR:
        return None
    try:
        return NormalizedDate(date(year, month, day), precision, raw)
    except ValueError:
        # e.g. February 30 — real, and it appears in the wild. Reject it.
        return None


def normalize_date(raw: str | int | None) -> NormalizedDate | None:
    """Parse an upstream date string. Returns ``None`` if it is unusable.

    >>> normalize_date("January 2024").value
    datetime.date(2024, 1, 1)
    >>> normalize_date("January 2024").precision
    'month'
    """
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    original = text
    text = re.sub(r"\s+", " ", text)

    if m := _ISO_DAY.match(text):
        y, mo, d = (int(g) for g in m.groups())
        return _build(y, mo, d, "day", original)

    if m := _COMPACT_DAY.match(text):
        y, mo, d = (int(g) for g in m.groups())
        return _build(y, mo, d, "day", original)

    if m := _NAME_DAY_YEAR.match(text):
        mo_name, d, y = m.groups()
        return _build(int(y), MONTHS[mo_name.lower()], int(d), "day", original)

    if m := _DAY_NAME_YEAR.match(text):
        d, mo_name, y = m.groups()
        return _build(int(y), MONTHS[mo_name.lower()], int(d), "day", original)

    if m := _ISO_MONTH.match(text):
        y, mo = (int(g) for g in m.groups())
        return _build(y, mo, 1, "month", original)

    if m := _COMPACT_MONTH.match(text):
        y, mo = (int(g) for g in m.groups())
        return _build(y, mo, 1, "month", original)

    if m := _NAME_YEAR.match(text):
        mo_name, y = m.groups()
        return _build(int(y), MONTHS[mo_name.lower()], 1, "month", original)

    if m := _YEAR_ONLY.match(text):
        return _build(int(m.group(1)), 1, 1, "year", original)

    return None


def normalize_to_date(raw: str | int | None) -> date | None:
    """Convenience wrapper for callers that only want the date."""
    parsed = normalize_date(raw)
    return parsed.value if parsed else None
