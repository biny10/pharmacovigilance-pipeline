"""Tests for the labeling helpers that do not need a database.

The sampling and suggestion code is exercised against fakes; the SQL paths are
covered by actually running `label` against Postgres.
"""

import pytest
import responses

from pv_pipeline.er import labeling
from pv_pipeline.http import HttpClient, RetryPolicy

APPROX_URL = "https://rxnav.nlm.nih.gov/REST/approximateTerm.json"


class FakeConn:
    """Minimal stand-in: records queries, replays canned rows."""

    def __init__(self, rows):
        self._rows = rows
        self.queries = []

    def execute(self, sql, params=None):
        self.queries.append((" ".join(sql.split()), params))
        return self

    def fetchall(self):
        return self._rows

    def fetchone(self):
        return self._rows[0] if self._rows else None


@pytest.fixture
def http():
    return HttpClient(
        rate_limit_per_min=10_000,
        retry=RetryPolicy(max_attempts=2, base_delay=0.0, max_delay=0.0),
    )


# ---------------------------------------------------------------------------
# Sampling
# ---------------------------------------------------------------------------
def test_strata_shares_sum_to_one():
    assert sum(share for _, _, share in labeling.STRATA) == pytest.approx(1.0)


def test_sample_only_draws_from_the_unresolved_tail():
    """Labeling FDA-resolved mentions would just re-derive the silver set."""
    conn = FakeConn([(1, "ZARATOR", 2)])
    labeling.sample_for_labeling(conn, count=3)
    assert all("fda_rxcui IS NULL" in q for q, _ in conn.queries)


def test_sample_skips_already_labeled_by_default():
    conn = FakeConn([(1, "ZARATOR", 2)])
    labeling.sample_for_labeling(conn, count=3)
    assert all("NOT EXISTS" in q for q, _ in conn.queries)


def test_include_labeled_disables_that_filter():
    conn = FakeConn([(1, "ZARATOR", 2)])
    labeling.sample_for_labeling(conn, count=3, include_labeled=True)
    assert all("NOT EXISTS" not in q for q, _ in conn.queries)


def test_sampling_is_reproducible_for_a_given_seed():
    """A gold set that cannot be regenerated cannot be audited."""
    rows = [(i, f"DRUG{i}", 5) for i in range(50)]
    first = labeling.sample_for_labeling(FakeConn(rows), count=9, seed=7)
    second = labeling.sample_for_labeling(FakeConn(rows), count=9, seed=7)
    assert [c.mention_id for c in first] == [c.mention_id for c in second]


def test_different_seeds_draw_different_samples():
    rows = [(i, f"DRUG{i}", 5) for i in range(50)]
    a = labeling.sample_for_labeling(FakeConn(rows), count=9, seed=1)
    b = labeling.sample_for_labeling(FakeConn(rows), count=9, seed=2)
    assert [c.mention_id for c in a] != [c.mention_id for c in b]


def test_sample_records_the_stratum():
    rows = [(i, f"DRUG{i}", 5) for i in range(30)]
    sample = labeling.sample_for_labeling(FakeConn(rows), count=10)
    assert {c.stratum for c in sample} <= {"frequent", "mid", "rare"}


# ---------------------------------------------------------------------------
# Suggestions
# ---------------------------------------------------------------------------
@responses.activate
def test_suggestions_are_filtered_to_the_local_vocabulary(http):
    """A label pointing outside the target vocabulary would mark the resolver
    wrong for a concept it was never given the chance to find."""
    responses.add(
        responses.GET,
        APPROX_URL,
        json={
            "approximateGroup": {
                "candidate": [
                    {"rxcui": "83367", "score": "75"},
                    {"rxcui": "999999", "score": "70"},  # not in our vocabulary
                ]
            }
        },
    )
    conn = FakeConn([("83367", "atorvastatin")])
    result = labeling.suggest_concepts(http, conn, "ZARATOR")
    assert result == [("83367", "atorvastatin", 75.0)]


@responses.activate
def test_duplicate_rxcuis_are_collapsed(http):
    """RxNav returns the same rxcui once per matching atom."""
    responses.add(
        responses.GET,
        APPROX_URL,
        json={
            "approximateGroup": {
                "candidate": [{"rxcui": "83367", "score": "75"}] * 5
            }
        },
    )
    conn = FakeConn([("83367", "atorvastatin")])
    assert len(labeling.suggest_concepts(http, conn, "LIPITOR")) == 1


@responses.activate
def test_suggestions_sorted_by_score_descending(http):
    responses.add(
        responses.GET,
        APPROX_URL,
        json={
            "approximateGroup": {
                "candidate": [
                    {"rxcui": "111", "score": "10"},
                    {"rxcui": "222", "score": "90"},
                ]
            }
        },
    )
    conn = FakeConn([("111", "low"), ("222", "high")])
    assert [r[0] for r in labeling.suggest_concepts(http, conn, "X")] == ["222", "111"]


@responses.activate
def test_no_candidates_returns_empty(http):
    responses.add(responses.GET, APPROX_URL, json={"approximateGroup": {}})
    assert labeling.suggest_concepts(http, FakeConn([]), "ZZZZ") == []


@responses.activate
def test_404_from_rxnav_is_not_an_error(http):
    responses.add(responses.GET, APPROX_URL, status=404)
    assert labeling.suggest_concepts(http, FakeConn([]), "ZZZZ") == []


@responses.activate
def test_unparseable_score_does_not_crash(http):
    responses.add(
        responses.GET,
        APPROX_URL,
        json={"approximateGroup": {"candidate": [{"rxcui": "111", "score": "n/a"}]}},
    )
    conn = FakeConn([("111", "something")])
    assert labeling.suggest_concepts(http, conn, "X") == [("111", "something", 0.0)]
