"""Evaluation harness. Complete - this is the instrument, not the experiment.

Entity linking is not plain binary classification, because a prediction can be
wrong in two different ways: you can link to the wrong concept, or fail to link
something that had a right answer. The accounting below treats a wrong link as
*both* a false positive and a false negative, which is the standard convention
and the strict one - it refuses to let a confidently wrong answer look better
than an honest abstention.

    gold has a concept, prediction matches it    -> TP
    gold has a concept, prediction is different  -> FP and FN
    gold has a concept, prediction abstained     -> FN
    gold has no concept, prediction linked       -> FP
    gold has no concept, prediction abstained    -> TN
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class Metrics:
    tp: int = 0
    fp: int = 0
    fn: int = 0
    tn: int = 0
    evaluated: int = 0
    predicted: int = 0

    @property
    def precision(self) -> float:
        """Of the links made, how many were right."""
        denominator = self.tp + self.fp
        return self.tp / denominator if denominator else 0.0

    @property
    def recall(self) -> float:
        """Of the links that existed, how many were found."""
        denominator = self.tp + self.fn
        return self.tp / denominator if denominator else 0.0

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return 2 * p * r / (p + r) if (p + r) else 0.0

    @property
    def accuracy(self) -> float:
        return (self.tp + self.tn) / self.evaluated if self.evaluated else 0.0

    @property
    def coverage(self) -> float:
        """Fraction of evaluated mentions the resolver was willing to link.

        Read alongside precision. High precision with low coverage means the
        threshold is set so cautiously that most work is left undone.
        """
        return self.predicted / self.evaluated if self.evaluated else 0.0

    def as_dict(self) -> dict[str, float | int]:
        return {
            "tp": self.tp, "fp": self.fp, "fn": self.fn, "tn": self.tn,
            "evaluated": self.evaluated,
            "precision": round(self.precision, 4),
            "recall": round(self.recall, 4),
            "f1": round(self.f1, 4),
            "accuracy": round(self.accuracy, 4),
            "coverage": round(self.coverage, 4),
        }

    def format(self) -> str:
        return (
            f"precision={self.precision:.3f}  recall={self.recall:.3f}  "
            f"f1={self.f1:.3f}  coverage={self.coverage:.3f}  "
            f"(tp={self.tp} fp={self.fp} fn={self.fn} tn={self.tn} n={self.evaluated})"
        )


def evaluate(
    predictions: Mapping[int, str | None], gold: Mapping[int, str | None]
) -> Metrics:
    """Score predictions against gold labels.

    Only mentions present in ``gold`` are evaluated; a mention absent from
    ``predictions`` counts as an abstention.
    """
    tp = fp = fn = tn = 0
    predicted = 0

    for mention_id, truth in gold.items():
        guess = predictions.get(mention_id)
        if guess is not None:
            predicted += 1

        if truth is not None:
            if guess == truth:
                tp += 1
            elif guess is None:
                fn += 1
            else:
                fp += 1
                fn += 1
        else:
            if guess is None:
                tn += 1
            else:
                fp += 1

    return Metrics(
        tp=tp, fp=fp, fn=fn, tn=tn, evaluated=len(gold), predicted=predicted
    )


def blocking_recall(
    candidates: Mapping[int, set[str]], gold: Mapping[int, str | None]
) -> float:
    """Fraction of true concepts that survived blocking.

    Measure this *before* you tune scoring. It is the ceiling on recall: a true
    concept that blocking discarded cannot be recovered by any scorer, so if
    this reads 0.82, no amount of scoring work gets recall above 0.82.
    """
    linkable = [(m, r) for m, r in gold.items() if r is not None]
    if not linkable:
        return 0.0
    kept = sum(1 for mention_id, rxcui in linkable if rxcui in candidates.get(mention_id, ()))
    return kept / len(linkable)


def confusion_examples(
    predictions: Mapping[int, str | None],
    gold: Mapping[int, str | None],
    texts: Mapping[int, str],
    *,
    limit: int = 15,
) -> dict[str, list[tuple[str, str | None, str | None]]]:
    """Sample wrong answers, bucketed by how they were wrong.

    Aggregate metrics tell you how well you are doing; these tell you what to
    fix next. Look at them every time the number moves.
    """
    buckets: dict[str, list[tuple[str, str | None, str | None]]] = {
        "wrong_link": [], "missed": [], "spurious": [],
    }
    for mention_id, truth in gold.items():
        guess = predictions.get(mention_id)
        text = texts.get(mention_id, f"<mention {mention_id}>")
        if truth is not None and guess is not None and guess != truth:
            buckets["wrong_link"].append((text, truth, guess))
        elif truth is not None and guess is None:
            buckets["missed"].append((text, truth, None))
        elif truth is None and guess is not None:
            buckets["spurious"].append((text, None, guess))
    return {k: v[:limit] for k, v in buckets.items()}
