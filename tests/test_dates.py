from datetime import date

import pytest

from pv_pipeline.dates import normalize_date, normalize_to_date


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # ISO, the easy case
        ("2024-01-15", date(2024, 1, 15)),
        ("2024-1-5", date(2024, 1, 5)),
        ("2024/01/15", date(2024, 1, 15)),
        # FAERS compact forms
        ("20240115", date(2024, 1, 15)),
        (20240115, date(2024, 1, 15)),
        # ClinicalTrials.gov prose forms
        ("January 15, 2024", date(2024, 1, 15)),
        ("Jan 15, 2024", date(2024, 1, 15)),
        ("January 15 2024", date(2024, 1, 15)),
        ("15 January 2024", date(2024, 1, 15)),
        ("15th January 2024", date(2024, 1, 15)),
        ("  January   15,  2024 ", date(2024, 1, 15)),
        ("SEPT 3, 2024", date(2024, 9, 3)),
    ],
)
def test_day_precision(raw, expected):
    parsed = normalize_date(raw)
    assert parsed is not None
    assert parsed.value == expected
    assert parsed.precision == "day"
    assert parsed.is_exact


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2024-01", date(2024, 1, 1)),
        ("202401", date(2024, 1, 1)),
        ("January 2024", date(2024, 1, 1)),
        ("Jan 2024", date(2024, 1, 1)),
        ("December, 2024", date(2024, 12, 1)),
    ],
)
def test_month_precision_anchors_to_first(raw, expected):
    parsed = normalize_date(raw)
    assert parsed is not None
    assert parsed.value == expected
    assert parsed.precision == "month"
    assert not parsed.is_exact


def test_year_precision():
    parsed = normalize_date("2024")
    assert parsed is not None
    assert parsed.value == date(2024, 1, 1)
    assert parsed.precision == "year"


def test_raw_string_is_preserved():
    parsed = normalize_date("  January 2024 ")
    assert parsed is not None
    assert parsed.raw == "January 2024"


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "",
        "   ",
        "not a date",
        "2024-13-01",  # month 13
        "20240230",  # February 30 - real garbage that shows up upstream
        "1024-01-15",  # implausible year
        "01/15/2024",  # ambiguous US order: refuse rather than guess
        "15/01/2024",
    ],
)
def test_rejects_unusable(raw):
    assert normalize_date(raw) is None
    assert normalize_to_date(raw) is None


def test_ambiguity_is_refused_not_guessed():
    """A 2-digit-first date could be D/M or M/D. Silently picking one is a bug
    that surfaces months later, so the normalizer declines."""
    assert normalize_date("03/04/2024") is None
