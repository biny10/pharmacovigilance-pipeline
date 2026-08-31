"""Specification for er/blocking.py."""

import pytest

from pv_pipeline.er.blocking import BlockIndex, reduction_ratio, trigrams

pytestmark = pytest.mark.xfail(
    reason="Phase 2: implement er/blocking.py, then delete this marker",
    raises=NotImplementedError,
    strict=False,
)

# A miniature vocabulary standing in for the 19,786 real concepts.
VOCAB = [
    ("83367", "atorvastatin"),
    ("83366", "atorvastatin calcium"),
    ("153165", "lipitor"),
    ("6809", "metformin"),
    ("29046", "lisinopril"),
    ("36567", "simvastatin"),
]


# ---------------------------------------------------------------------------
# Trigrams - the pg_trgm convention exactly
# ---------------------------------------------------------------------------
def test_trigram_padding_matches_pg_trgm():
    """Two leading spaces, one trailing. Matching Postgres exactly means you
    can cross-check candidate sets against SELECT show_trgm(...) for free."""
    assert trigrams("cat") == {"  c", " ca", "cat", "at "}


def test_short_string_trigrams():
    assert trigrams("ab") == {"  a", " ab", "ab "}


def test_empty_string_has_no_trigrams():
    assert trigrams("") == set()


def test_trigrams_are_a_set_not_a_list():
    # Repeated substrings collapse; that is intended.
    assert isinstance(trigrams("aaaa"), set)


# ---------------------------------------------------------------------------
# Index construction and lookup
# ---------------------------------------------------------------------------
def test_build_records_concept_count():
    index = BlockIndex.build(VOCAB)
    assert index.concept_count == len(VOCAB)


def test_exact_match_is_a_candidate():
    index = BlockIndex.build(VOCAB)
    assert "83367" in index.candidates("atorvastatin")


def test_unrelated_concepts_are_excluded():
    index = BlockIndex.build(VOCAB)
    candidates = index.candidates("atorvastatin", min_shared=3)
    assert "6809" not in candidates      # metformin
    assert "29046" not in candidates     # lisinopril


def test_substring_relationship_survives_blocking():
    index = BlockIndex.build(VOCAB)
    candidates = index.candidates("atorvastatin calcium")
    assert "83367" in candidates
    assert "83366" in candidates


def test_misspelling_survives_blocking():
    """ATORVASTATINE appears in the data. Trigram blocking exists precisely so
    that one wrong letter does not lose the true concept."""
    index = BlockIndex.build(VOCAB)
    assert "83367" in index.candidates("atorvastatine")


def test_candidates_ordered_by_shared_key_count():
    index = BlockIndex.build(VOCAB)
    candidates = index.candidates("atorvastatin")
    assert candidates[0] == "83367"  # exact match shares the most


def test_max_candidates_truncates():
    index = BlockIndex.build(VOCAB)
    assert len(index.candidates("atorvastatin", max_candidates=1)) == 1


def test_min_shared_filters():
    index = BlockIndex.build(VOCAB)
    permissive = index.candidates("atorvastatin", min_shared=1)
    strict = index.candidates("atorvastatin", min_shared=8)
    assert len(strict) <= len(permissive)


def test_ordering_is_deterministic():
    """Non-deterministic candidate sets make two evaluation runs
    incomparable."""
    index = BlockIndex.build(VOCAB)
    assert index.candidates("statin") == index.candidates("statin")


def test_empty_query_returns_nothing():
    index = BlockIndex.build(VOCAB)
    assert index.candidates("") == []


def test_query_with_no_shared_keys_returns_nothing():
    index = BlockIndex.build(VOCAB)
    assert index.candidates("zzzzzzzz") == []


# ---------------------------------------------------------------------------
# Reduction ratio - the number that goes on the resume
# ---------------------------------------------------------------------------
def test_reduction_ratio_basic():
    # 100 x 1000 = 100,000 possible pairs; 1,000 survived.
    assert reduction_ratio(1000, 100, 1000) == pytest.approx(0.99)


def test_no_reduction_when_everything_survives():
    assert reduction_ratio(100_000, 100, 1000) == pytest.approx(0.0)


def test_total_reduction_when_nothing_survives():
    assert reduction_ratio(0, 100, 1000) == pytest.approx(1.0)


def test_reduction_ratio_handles_empty_inputs():
    assert reduction_ratio(0, 0, 0) == 0.0


def test_reduction_ratio_at_real_scale():
    """6,005 mentions x 19,786 concepts = 118,814,330 pairs. Keeping 50 per
    mention is a 99.75% reduction - the shape of the number you are aiming
    for, and one you must report next to blocking recall."""
    ratio = reduction_ratio(6005 * 50, 6005, 19786)
    assert 0.99 < ratio < 1.0
