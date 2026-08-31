"""Specification for er/scoring.py.

The Jaro and Jaro-Winkler reference values are the canonical ones from
Winkler's own papers. If your implementation reproduces MARTHA/MARHTA,
DIXON/DICKSONX and DWAYNE/DUANE, the match window and transposition count are
almost certainly right - those three cases are chosen to catch the classic
off-by-one.
"""

import pytest

from pv_pipeline.er.scoring import (
    Features,
    decide,
    extract_features,
    jaro,
    jaro_winkler,
    score,
    token_jaccard,
)

pytestmark = pytest.mark.xfail(
    reason="Phase 2: implement er/scoring.py, then delete this marker",
    raises=NotImplementedError,
    strict=False,
)


# ---------------------------------------------------------------------------
# Jaro
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        ("MARTHA", "MARHTA", 0.9444),
        ("DIXON", "DICKSONX", 0.7667),
        ("DWAYNE", "DUANE", 0.8222),
    ],
)
def test_jaro_reference_values(a, b, expected):
    assert jaro(a, b) == pytest.approx(expected, abs=1e-3)


def test_jaro_identical_strings():
    assert jaro("atorvastatin", "atorvastatin") == pytest.approx(1.0)


def test_jaro_both_empty():
    assert jaro("", "") == pytest.approx(1.0)


def test_jaro_one_empty():
    assert jaro("atorvastatin", "") == pytest.approx(0.0)


def test_jaro_nothing_in_common():
    assert jaro("abc", "xyz") == pytest.approx(0.0)


def test_jaro_is_symmetric():
    assert jaro("lipitor", "lipator") == pytest.approx(jaro("lipator", "lipitor"))


# ---------------------------------------------------------------------------
# Jaro-Winkler
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        ("MARTHA", "MARHTA", 0.9611),
        ("DIXON", "DICKSONX", 0.8133),
        ("DWAYNE", "DUANE", 0.8400),
    ],
)
def test_jaro_winkler_reference_values(a, b, expected):
    assert jaro_winkler(a, b) == pytest.approx(expected, abs=1e-3)


def test_prefix_boost_is_capped_at_four():
    """Without the cap, long shared prefixes push scores past 1.0."""
    assert jaro_winkler("abcdefghij", "abcdefghix") <= 1.0


def test_winkler_never_scores_below_jaro():
    for a, b in [("lipitor", "lipator"), ("metformin", "metfarmin"), ("a", "b")]:
        assert jaro_winkler(a, b) >= jaro(a, b) - 1e-9


def test_typo_scores_high():
    # ATORVASTATINE is a real surface form in the data.
    assert jaro_winkler("atorvastatine", "atorvastatin") > 0.95


def test_different_drugs_score_low():
    assert jaro_winkler("atorvastatin", "metformin") < 0.7


# ---------------------------------------------------------------------------
# Token Jaccard
# ---------------------------------------------------------------------------
def test_token_order_does_not_matter():
    """The case Jaro-Winkler handles badly."""
    assert token_jaccard("atorvastatin calcium", "calcium atorvastatin") == pytest.approx(1.0)


def test_partial_token_overlap():
    # {atorvastatin} vs {atorvastatin, calcium} -> 1 shared of 2 total
    assert token_jaccard("atorvastatin", "atorvastatin calcium") == pytest.approx(0.5)


def test_no_token_overlap():
    assert token_jaccard("atorvastatin", "metformin") == pytest.approx(0.0)


def test_token_jaccard_both_empty():
    assert token_jaccard("", "") == pytest.approx(1.0)


def test_token_jaccard_one_empty():
    assert token_jaccard("atorvastatin", "") == pytest.approx(0.0)


def test_duplicate_tokens_do_not_change_the_score():
    assert token_jaccard("calcium calcium", "calcium") == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# Features
# ---------------------------------------------------------------------------
def test_exact_match_flagged():
    assert extract_features("atorvastatin", "atorvastatin").exact is True


def test_non_exact_not_flagged():
    assert extract_features("atorvastatin", "atorvastatin calcium").exact is False


def test_prefix_match_flagged():
    assert extract_features("atorva", "atorvastatin").prefix_match is True


def test_len_ratio_guards_against_short_string_false_matches():
    """"iron" against "irbesartan sodium" scores deceptively well on
    character metrics. The length ratio is the cheap defence."""
    short = extract_features("iron", "irbesartan sodium")
    same = extract_features("atorvastatin", "atorvastatin")
    assert short.len_ratio < 0.5
    assert same.len_ratio == pytest.approx(1.0)


def test_features_serialize_for_storage():
    keys = set(extract_features("a", "a").as_dict())
    assert {"jw", "jaccard", "exact", "len_ratio"} <= keys


# ---------------------------------------------------------------------------
# score()
# ---------------------------------------------------------------------------
def test_score_is_bounded():
    for pair in [("atorvastatin", "atorvastatin"), ("iron", "irbesartan"), ("", "")]:
        assert 0.0 <= score(extract_features(*pair)) <= 1.0


def test_exact_match_scores_at_the_top():
    assert score(extract_features("atorvastatin", "atorvastatin")) == pytest.approx(1.0)


def test_better_match_scores_higher():
    good = score(extract_features("atorvastatine", "atorvastatin"))
    bad = score(extract_features("metformin", "atorvastatin"))
    assert good > bad


# ---------------------------------------------------------------------------
# decide()
# ---------------------------------------------------------------------------
def _features(jw: float) -> Features:
    return Features(jw=jw, jaccard=jw, exact=False, prefix_match=False, len_ratio=1.0)


def test_picks_the_highest_scoring_candidate():
    decision = decide(
        [("111", _features(0.90)), ("222", _features(0.99)), ("333", _features(0.80))],
        threshold=0.5,
    )
    assert decision.rxcui == "222"


def test_abstains_below_threshold():
    """An unresolved mention is a countable gap. A confidently wrong RxCUI
    silently corrupts every Phase 4 statistic built on it."""
    decision = decide([("111", _features(0.40))], threshold=0.85)
    assert decision.rxcui is None


def test_abstention_still_reports_the_best_score():
    decision = decide([("111", _features(0.40))], threshold=0.85)
    assert decision.score == pytest.approx(score(_features(0.40)))


def test_empty_candidate_list_abstains():
    assert decide([], threshold=0.85).rxcui is None


def test_ties_break_deterministically_on_rxcui():
    decision = decide([("999", _features(0.9)), ("111", _features(0.9))], threshold=0.5)
    assert decision.rxcui == "111"


def test_winning_features_are_returned_for_explainability():
    decision = decide([("111", _features(0.99))], threshold=0.5)
    assert decision.features is not None
    assert decision.features.jw == pytest.approx(0.99)
