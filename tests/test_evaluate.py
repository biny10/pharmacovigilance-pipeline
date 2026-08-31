"""Tests for the evaluation harness. This module is complete, so these pass.

They are here so you can trust the instrument before you trust its readings.
"""

import pytest

from pv_pipeline.er.evaluate import blocking_recall, confusion_examples, evaluate


def test_all_correct():
    m = evaluate({1: "A", 2: "B"}, {1: "A", 2: "B"})
    assert (m.tp, m.fp, m.fn) == (2, 0, 0)
    assert m.precision == 1.0 and m.recall == 1.0 and m.f1 == 1.0


def test_abstention_costs_recall_but_not_precision():
    m = evaluate({1: "A", 2: None}, {1: "A", 2: "B"})
    assert (m.tp, m.fp, m.fn) == (1, 0, 1)
    assert m.precision == 1.0
    assert m.recall == pytest.approx(0.5)


def test_wrong_link_counts_as_both_fp_and_fn():
    """The strict convention: a confidently wrong answer must not score better
    than an honest abstention."""
    wrong = evaluate({1: "X"}, {1: "A"})
    assert (wrong.tp, wrong.fp, wrong.fn) == (0, 1, 1)

    abstained = evaluate({1: None}, {1: "A"})
    assert wrong.f1 <= abstained.f1


def test_spurious_link_when_no_true_match_exists():
    m = evaluate({1: "A"}, {1: None})
    assert (m.tp, m.fp, m.fn, m.tn) == (0, 1, 0, 0)


def test_correct_abstention_is_a_true_negative():
    m = evaluate({1: None}, {1: None})
    assert m.tn == 1
    assert m.accuracy == 1.0


def test_missing_prediction_is_treated_as_abstention():
    m = evaluate({}, {1: "A"})
    assert m.fn == 1


def test_predictions_outside_gold_are_ignored():
    m = evaluate({1: "A", 99: "Z"}, {1: "A"})
    assert m.evaluated == 1
    assert m.tp == 1


def test_coverage_reports_willingness_to_link():
    m = evaluate({1: "A", 2: None, 3: None}, {1: "A", 2: "B", 3: "C"})
    assert m.coverage == pytest.approx(1 / 3)


def test_empty_gold_is_all_zeros_not_a_crash():
    m = evaluate({}, {})
    assert (m.precision, m.recall, m.f1, m.accuracy) == (0.0, 0.0, 0.0, 0.0)


def test_blocking_recall_is_the_ceiling_on_recall():
    """A true concept dropped by blocking can never be recovered downstream."""
    gold = {1: "A", 2: "B", 3: "C"}
    candidates = {1: {"A", "X"}, 2: {"Y"}, 3: {"C"}}
    assert blocking_recall(candidates, gold) == pytest.approx(2 / 3)


def test_blocking_recall_ignores_unlinkable_mentions():
    assert blocking_recall({1: {"A"}}, {1: "A", 2: None}) == pytest.approx(1.0)


def test_blocking_recall_with_nothing_linkable():
    assert blocking_recall({}, {1: None}) == 0.0


def test_confusion_examples_bucket_by_failure_mode():
    gold = {1: "A", 2: "B", 3: None}
    predictions = {1: "X", 2: None, 3: "C"}
    texts = {1: "LIPITOR", 2: "TAHOR", 3: "UNKNOWN"}

    buckets = confusion_examples(predictions, gold, texts)

    assert buckets["wrong_link"] == [("LIPITOR", "A", "X")]
    assert buckets["missed"] == [("TAHOR", "B", None)]
    assert buckets["spurious"] == [("UNKNOWN", None, "C")]


def test_confusion_examples_respect_limit():
    gold = {i: "A" for i in range(20)}
    predictions = {i: "X" for i in range(20)}
    buckets = confusion_examples(predictions, gold, {}, limit=5)
    assert len(buckets["wrong_link"]) == 5
