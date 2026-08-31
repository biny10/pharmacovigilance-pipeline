"""Blocking.  >>> YOURS TO IMPLEMENT <<<

The arithmetic that makes this necessary:

    6,005 mentions  x  19,786 RxNorm concepts  =  118,814,330 pairs

At even 10 microseconds per Jaro-Winkler comparison that is about twenty
minutes of pure CPU, and it scales quadratically the moment you widen the drug
list. Blocking is the standard fix: cheaply partition both sides so that only
pairs sharing a *block* ever get scored.

The trade is always the same, and naming it is half of understanding it:

    aggressive blocking  ->  fewer comparisons, but you may drop true matches
    permissive blocking  ->  keeps true matches, but saves less work

So there are two numbers, not one, and you must report both:

    reduction ratio   how much work you avoided        (want: high)
    blocking recall   fraction of true pairs surviving (want: ~1.0)

A reduction ratio of 99.9% is worthless if blocking recall is 0.6, because a
true match dropped here can never be recovered by any scorer downstream. Quote
them together or the number means nothing.

Character trigrams are the suggested key: robust to the misspellings and
affixes all over FAERS ("atorvastatine" shares most of its trigrams with
"atorvastatin"), and the same scheme Postgres implements in pg_trgm - so you
can compare your Python numbers against a SQL implementation for free.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass


def trigrams(text: str) -> set[str]:
    """Character trigrams of ``text``, padded the way pg_trgm pads.

    The convention: two leading spaces and one trailing space, then every
    3-character window. ``"cat"`` becomes ``"  cat "`` and yields::

        {"  c", " ca", "cat", "at "}

    Matching pg_trgm exactly is worth the small effort - it means you can
    cross-check your candidate sets against ``SELECT show_trgm(...)`` and
    against a GIN index built on the same principle.

    Blank or ``None``-ish input returns an empty set.
    """
    raise NotImplementedError("Phase 2: implement trigrams")


@dataclass
class BlockIndex:
    """Inverted index from block key to the concepts carrying that key.

    Built once over the RxNorm vocabulary, then queried once per mention. The
    whole point is that building is O(concepts) and querying is O(keys in the
    mention), never O(concepts) per mention.
    """

    postings: dict[str, set[str]]
    concept_count: int = 0

    @classmethod
    def build(cls, concepts: Iterable[tuple[str, str]]) -> BlockIndex:
        """Build from ``(rxcui, normalized_name)`` pairs.

        For each concept, compute its block keys and add the rxcui to the
        posting list of each key.
        """
        raise NotImplementedError("Phase 2: implement BlockIndex.build")

    def candidates(
        self,
        text: str,
        *,
        min_shared: int = 1,
        max_candidates: int | None = None,
    ) -> list[str]:
        """Return rxcuis sharing at least ``min_shared`` block keys with ``text``.

        Ordered by number of shared keys, descending - it is a cheap proxy for
        similarity and makes ``max_candidates`` a sensible truncation rather
        than an arbitrary one. Ties break on rxcui ascending so the output is
        deterministic; non-deterministic candidate sets make evaluation runs
        impossible to compare.

        ``max_candidates`` caps the returned list. Raising ``min_shared`` is
        the aggressive knob; lowering ``max_candidates`` is the cheap one. They
        fail differently - one drops rare-trigram drugs, the other drops
        crowded ones. Try both and look at what each loses.
        """
        raise NotImplementedError("Phase 2: implement BlockIndex.candidates")


def reduction_ratio(candidate_pairs: int, n_mentions: int, n_concepts: int) -> float:
    """Fraction of the full cross product that blocking eliminated.

        1 - (candidate_pairs / (n_mentions * n_concepts))

    Returns 0.0 when the full product is zero. This is the number SPEC.md wants
    on the resume, so make sure it is computed from real counts and not from a
    hopeful estimate.
    """
    raise NotImplementedError("Phase 2: implement reduction_ratio")
