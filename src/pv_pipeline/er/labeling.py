"""Hand-labeling support for the gold evaluation set. Complete.

The silver labels (openFDA's own rxcui) are free but biased: FDA only annotates
surface forms it could tie to a labeled product, so that set systematically
excludes the hard cases. Measuring only against it flatters you.

This module samples from the 4,357 mentions FDA left unmapped - where the real
difficulty is - and helps you label them by hand.

**Label before you measure.** Labels created after you have seen your
resolver's output drift toward agreeing with it, and you will not notice it
happening. Doing this first is what makes the eventual number mean something.

RxNav's ``approximateTerm`` endpoint provides *suggestions* only. It is a
different matcher than the one you are building, so it is legitimate as a
labeling aid - but you are the labeler, and accepting its answer uncritically
turns your gold set into a measurement of how well you imitate RxNav. When it
is wrong, say so; those are the interesting rows.
"""

from __future__ import annotations

import logging
import random
from dataclasses import dataclass
from typing import Any

import psycopg

from ..http import HttpClient
from ..sources.rxnorm import BASE_URL

log = logging.getLogger(__name__)

# Reproducibility: the same seed must always draw the same sample, or a label
# set cannot be regenerated or audited.
DEFAULT_SEED = 20260901

# Stratify so the sample is not swamped by one-off junk. Frequent mentions
# matter more to downstream statistics; rare ones are where matching is hard.
STRATA = (
    ("frequent", "occurrences >= 10", 0.40),
    ("mid", "occurrences BETWEEN 3 AND 9", 0.30),
    ("rare", "occurrences <= 2", 0.30),
)


@dataclass
class LabelCandidate:
    mention_id: int
    raw_text: str
    occurrences: int
    stratum: str


def sample_for_labeling(
    conn: psycopg.Connection,
    *,
    count: int = 200,
    seed: int = DEFAULT_SEED,
    include_labeled: bool = False,
) -> list[LabelCandidate]:
    """Draw a stratified sample from the mentions FDA could not resolve."""
    rng = random.Random(seed)
    chosen: list[LabelCandidate] = []

    for name, predicate, share in STRATA:
        wanted = int(round(count * share))
        if wanted <= 0:
            continue
        sql = f"""
            SELECT mention_id, raw_text, occurrences
              FROM er.mention m
             WHERE fda_rxcui IS NULL
               AND {predicate}
        """
        if not include_labeled:
            sql += """
               AND NOT EXISTS (
                   SELECT 1 FROM er.eval_label l
                    WHERE l.mention_id = m.mention_id AND l.source = 'hand')
            """
        sql += " ORDER BY mention_id"
        # Copy before shuffling: never mutate a list handed to us by the
        # caller. Reproducibility is the entire point of the seed, and it must
        # not depend on whether the driver returns a fresh list each time.
        pool = list(conn.execute(sql).fetchall())
        rng.shuffle(pool)
        for row in pool[:wanted]:
            chosen.append(
                LabelCandidate(int(row[0]), row[1], int(row[2]), name)
            )

    rng.shuffle(chosen)
    return chosen


def suggest_concepts(
    http: HttpClient,
    conn: psycopg.Connection,
    text: str,
    *,
    limit: int = 6,
) -> list[tuple[str, str, float]]:
    """Suggestions from RxNav's approximate matcher: ``(rxcui, name, score)``.

    Only rxcuis present in ``er.rxnorm_concept`` are returned, because a label
    pointing outside the target vocabulary would be unmatchable by
    construction - you would be marking your resolver wrong for a concept it
    was never given the chance to find.
    """
    body = http.get_json(
        f"{BASE_URL}/approximateTerm.json",
        {"term": text, "maxEntries": limit * 4},
        none_on_404=True,
    )
    raw: list[dict[str, Any]] = ((body or {}).get("approximateGroup") or {}).get(
        "candidate"
    ) or []

    seen: dict[str, float] = {}
    for candidate in raw:
        rxcui = candidate.get("rxcui")
        if not rxcui or rxcui in seen:
            continue
        try:
            seen[str(rxcui)] = float(candidate.get("score", 0))
        except (TypeError, ValueError):
            seen[str(rxcui)] = 0.0

    if not seen:
        return []

    rows = conn.execute(
        "SELECT rxcui, name FROM er.rxnorm_concept WHERE rxcui = ANY(%s)",
        (list(seen),),
    ).fetchall()
    names = {r[0]: r[1] for r in rows}

    resolved = [
        (rxcui, names[rxcui], score) for rxcui, score in seen.items() if rxcui in names
    ]
    resolved.sort(key=lambda t: (-t[2], t[0]))
    return resolved[:limit]


def save_label(
    conn: psycopg.Connection,
    mention_id: int,
    rxcui: str | None,
    *,
    is_match: bool,
    note: str | None = None,
) -> None:
    """Record one hand label. Re-labeling a mention overwrites the old value."""
    conn.execute(
        """
        INSERT INTO er.eval_label (mention_id, rxcui, is_match, source, note)
        VALUES (%s, %s, %s, 'hand', %s)
        ON CONFLICT (mention_id, source) DO UPDATE
           SET rxcui = EXCLUDED.rxcui,
               is_match = EXCLUDED.is_match,
               note = EXCLUDED.note,
               labeled_at = now()
        """,
        (mention_id, rxcui, is_match, note),
    )
    conn.commit()


def concept_exists(conn: psycopg.Connection, rxcui: str) -> str | None:
    """Return the concept name if the rxcui is in our vocabulary, else None."""
    row = conn.execute(
        "SELECT name FROM er.rxnorm_concept WHERE rxcui = %s", (rxcui,)
    ).fetchone()
    return row[0] if row else None


def gold_labels(conn: psycopg.Connection) -> dict[int, str | None]:
    """Hand labels, in the shape ``evaluate()`` expects.

    A mention labeled "no correct concept exists" maps to ``None``, which is a
    real answer - the resolver is expected to abstain on it.
    """
    rows = conn.execute(
        """
        SELECT mention_id, CASE WHEN is_match THEN rxcui ELSE NULL END
          FROM er.eval_label WHERE source = 'hand'
        """
    ).fetchall()
    return {int(r[0]): r[1] for r in rows}


def labeling_progress(conn: psycopg.Connection) -> dict[str, int]:
    row = conn.execute(
        """
        SELECT count(*),
               count(*) FILTER (WHERE is_match),
               count(*) FILTER (WHERE NOT is_match)
          FROM er.eval_label WHERE source = 'hand'
        """
    ).fetchone()
    return {
        "labeled": int(row[0]) if row else 0,
        "matched": int(row[1]) if row else 0,
        "no_match": int(row[2]) if row else 0,
    }
