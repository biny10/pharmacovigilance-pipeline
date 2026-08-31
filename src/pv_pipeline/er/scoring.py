"""Similarity scoring and the match decision.  >>> YOURS TO IMPLEMENT <<<

Blocking says which pairs are worth looking at. Scoring says which of them are
actually the same drug.

Two metrics, because they fail in opposite directions:

**Jaro-Winkler** is character-level and rewards a shared prefix. Good for
typos and inflections - "atorvastatin" vs "atorvastatine". Bad at word order:
"atorvastatin calcium" vs "calcium atorvastatin" scores poorly despite being
the same thing.

**Token Jaccard** is word-level and ignores order entirely. Good at the case
Jaro-Winkler fails. Bad at typos, since one changed letter makes a token
wholly different.

Neither alone is enough, which is why the feature vector carries both and the
combination is yours to choose.

A note on what you cannot win. "TAHOR (ATORVASTATIN CALCIUM)" is a French
brand for atorvastatin; "ZARATOR" is another. No character or token metric
will ever link the *brand* strings to "atorvastatin" - the information is not
in them. It is in the parenthetical, which is why normalize keeps it. When you
report results, distinguish pairs you got wrong from pairs that were never
learnable from the string alone. That distinction is the difference between a
result and an excuse.
"""

from __future__ import annotations

from dataclasses import dataclass


def jaro(a: str, b: str) -> float:
    """Jaro similarity in [0, 1].

    Two characters match if they are equal and within
    ``floor(max(len(a), len(b)) / 2) - 1`` positions of each other. Then::

        jaro = (m/|a| + m/|b| + (m - t)/m) / 3

    where ``m`` is the number of matching characters and ``t`` is half the
    number of transpositions.

    Both empty -> 1.0. Exactly one empty, or no matches -> 0.0.

    The off-by-one in the match window is where nearly everyone gets this
    wrong; the reference values in the tests will catch it.
    """
    raise NotImplementedError("Phase 2: implement jaro")


def jaro_winkler(a: str, b: str, *, prefix_weight: float = 0.1, max_prefix: int = 4) -> float:
    """Jaro-Winkler similarity in [0, 1].

        jw = jaro + (prefix_length * prefix_weight * (1 - jaro))

    where ``prefix_length`` is the shared leading-character count, capped at
    ``max_prefix``. The boost exists because human errors cluster at the ends
    of words, not the beginnings - which suits drug names, where a shared stem
    is strong evidence ("-statin", "-prazole", "-oxetine").
    """
    raise NotImplementedError("Phase 2: implement jaro_winkler")


def token_jaccard(a: str, b: str) -> float:
    """Jaccard similarity over whitespace-separated token *sets*.

        |A n B| / |A u B|

    Both empty -> 1.0. Exactly one empty -> 0.0. Order-insensitive and
    duplicate-insensitive, by construction.

    Named for what it is. SPEC.md says "token-set ratio", which in the
    fuzzywuzzy sense is a more elaborate thing involving sorted intersections
    and partial ratios; this is its simpler cousin. Implement the elaborate one
    later if the numbers justify it, but do not call this that.
    """
    raise NotImplementedError("Phase 2: implement token_jaccard")


@dataclass(frozen=True)
class Features:
    """Feature vector for one (mention, concept) pair.

    Stored as JSON on ``er.match`` so any decision can be explained months
    later. "Why did it pick that concept" is a question you will be asked.
    """

    jw: float
    jaccard: float
    exact: bool
    prefix_match: bool
    len_ratio: float
    via_parenthetical: bool = False

    def as_dict(self) -> dict[str, float | bool]:
        return {
            "jw": self.jw,
            "jaccard": self.jaccard,
            "exact": self.exact,
            "prefix_match": self.prefix_match,
            "len_ratio": self.len_ratio,
            "via_parenthetical": self.via_parenthetical,
        }


def extract_features(mention_text: str, concept_name: str) -> Features:
    """Build the feature vector for one pair.

    ``exact``        the two normalized strings are identical
    ``prefix_match`` one is a prefix of the other (catches truncations)
    ``len_ratio``    ``min(len) / max(len)``, 1.0 when both empty - a cheap
                     guard against "iron" matching "irbesartan sodium"
    """
    raise NotImplementedError("Phase 2: implement extract_features")


def score(features: Features) -> float:
    """Collapse features to a single score in [0, 1].

    Start with a weighted sum you can defend, look at what it gets wrong, and
    adjust. A reasonable starting point::

        1.0                       if exact
        0.6 * jw + 0.4 * jaccard  otherwise

    SPEC.md suggests a classifier, and that is a good Phase 2.5 - fit logistic
    regression on the FDA silver labels once a hand-tuned baseline exists. Do
    the baseline first: you need something to say the classifier beat, and a
    weighted sum you understand is worth more in an interview than a model you
    cannot explain.
    """
    raise NotImplementedError("Phase 2: implement score")


@dataclass(frozen=True)
class Decision:
    rxcui: str | None
    score: float
    features: Features | None


def decide(
    scored: list[tuple[str, Features]], *, threshold: float = 0.85
) -> Decision:
    """Pick the best candidate, or none of them.

    Highest score wins. Ties break on rxcui ascending, for determinism. If the
    best score is below ``threshold``, return ``Decision(None, best_score,
    None)`` - an explicit abstention.

    Abstaining matters more than it looks. An unresolved mention is a visible
    gap you can count and improve; a confidently wrong RxCUI silently corrupts
    every disproportionality statistic computed on top of it in Phase 4. When
    the evidence is weak, say so.
    """
    raise NotImplementedError("Phase 2: implement decide")
