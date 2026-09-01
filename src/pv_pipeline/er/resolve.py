"""Resolution pipeline orchestration. Complete.

Wires your three modules together and records the run. This file will raise
NotImplementedError until normalize, blocking, and scoring are implemented -
that is expected, and it means the moment they work, the whole pipeline runs
end to end without further plumbing.

Everything is held in memory: ~6k mentions against ~20k concepts is a few
megabytes. If the drug list widens by an order of magnitude, the blocking
index is the first thing to push into Postgres - which is why the schema
carries a GIN trigram index on both sides already.
"""

from __future__ import annotations

import logging
import time
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from ..config import Settings
from . import blocking, evaluate, labeling, mentions, normalize, scoring, vocabulary

log = logging.getLogger(__name__)


def normalize_all(conn: psycopg.Connection) -> tuple[int, int]:
    """Normalize every mention and every concept name, storing both."""
    mention_rows = [
        (mention_id, normalize.normalize_mention(text).text)
        for mention_id, text in mentions.load_mentions(conn)
    ]
    n_mentions = mentions.store_normalized(conn, mention_rows)

    concept_rows = [
        (rxcui, normalize.normalize_concept_name(name))
        for rxcui, name in vocabulary.load_concepts(conn)
    ]
    n_concepts = vocabulary.store_normalized_concepts(conn, concept_rows)

    log.info("normalized mentions=%d concepts=%d", n_mentions, n_concepts)
    return n_mentions, n_concepts


def build_candidates(
    conn: psycopg.Connection, settings: Settings
) -> tuple[dict[int, list[str]], dict[str, Any]]:
    """Block, and report how much work it saved."""
    concepts = vocabulary.load_concepts(conn, normalized=True)
    mention_rows = [
        (mention_id, text)
        for mention_id, text in conn.execute(
            "SELECT mention_id, normalized_text FROM er.mention "
            "WHERE normalized_text IS NOT NULL AND normalized_text <> ''"
        ).fetchall()
    ]

    started = time.monotonic()
    index = blocking.BlockIndex.build(concepts)
    candidates: dict[int, list[str]] = {
        mention_id: index.candidates(
            text,
            min_shared=settings.er_min_shared_blocks,
            max_candidates=settings.er_max_candidates,
        )
        for mention_id, text in mention_rows
    }
    elapsed = time.monotonic() - started

    pairs = sum(len(v) for v in candidates.values())
    full = len(mention_rows) * len(concepts)
    stats = {
        "mentions": len(mention_rows),
        "concepts": len(concepts),
        "candidate_pairs": pairs,
        "full_pairs": full,
        "reduction_ratio": blocking.reduction_ratio(pairs, len(mention_rows), len(concepts)),
        "elapsed_s": round(elapsed, 2),
    }
    log.info(
        "blocking pairs=%d of %d reduction=%.4f elapsed=%.1fs",
        pairs, full, stats["reduction_ratio"], elapsed,
    )

    with conn.cursor() as cur:
        cur.execute("TRUNCATE er.candidate")
        rows = [(m, r) for m, cands in candidates.items() for r in cands]
        if rows:
            cur.executemany(
                "INSERT INTO er.candidate (mention_id, rxcui) VALUES (%s, %s) "
                "ON CONFLICT DO NOTHING",
                rows,
            )
    conn.commit()
    return candidates, stats


def score_and_decide(
    conn: psycopg.Connection,
    settings: Settings,
    candidates: dict[int, list[str]],
    run_id: int | None = None,
) -> dict[int, str | None]:
    """Score every surviving pair and pick a winner per mention."""
    concept_names = dict(vocabulary.load_concepts(conn, normalized=True))
    mention_texts = {
        int(r[0]): r[1]
        for r in conn.execute(
            "SELECT mention_id, normalized_text FROM er.mention "
            "WHERE normalized_text IS NOT NULL"
        ).fetchall()
    }

    predictions: dict[int, str | None] = {}
    rows: list[tuple[Any, ...]] = []

    for mention_id, rxcuis in candidates.items():
        text = mention_texts.get(mention_id, "")
        scored = [
            (rxcui, scoring.extract_features(text, concept_names[rxcui]))
            for rxcui in rxcuis
            if rxcui in concept_names
        ]
        decision = scoring.decide(scored, threshold=settings.er_match_threshold)
        predictions[mention_id] = decision.rxcui
        rows.append(
            (
                mention_id,
                decision.rxcui,
                decision.score,
                Jsonb(decision.features.as_dict() if decision.features else {}),
                run_id,
            )
        )

    with conn.cursor() as cur:
        cur.execute("TRUNCATE er.match")
        if rows:
            cur.executemany(
                "INSERT INTO er.match (mention_id, rxcui, score, features, run_id) "
                "VALUES (%s, %s, %s, %s, %s)",
                rows,
            )
    conn.commit()

    linked = sum(1 for v in predictions.values() if v)
    log.info("scored mentions=%d linked=%d", len(predictions), linked)
    return predictions


def run_resolution(conn: psycopg.Connection, settings: Settings) -> dict[str, Any]:
    """Normalize, block, score, evaluate. Records a row in er.resolution_run."""
    params = {
        "threshold": settings.er_match_threshold,
        "max_candidates": settings.er_max_candidates,
        "min_shared_blocks": settings.er_min_shared_blocks,
    }
    row = conn.execute(
        "INSERT INTO er.resolution_run (params) VALUES (%s) RETURNING run_id",
        (Jsonb(params),),
    ).fetchone()
    conn.commit()
    run_id = int(row[0]) if row else 0

    try:
        normalize_all(conn)
        candidates, stats = build_candidates(conn, settings)
        predictions = score_and_decide(conn, settings, candidates, run_id)

        candidate_sets = {m: set(c) for m, c in candidates.items()}

        # Silver: FDA's own annotation. Free and plentiful, but biased toward
        # the easy cases, because FDA only annotates what it could resolve.
        silver = mentions.silver_labels(conn)
        metrics = evaluate.evaluate(predictions, silver)
        block_recall = evaluate.blocking_recall(candidate_sets, silver)

        # Gold: your hand labels, drawn from the tail FDA could not resolve.
        # Smaller, harder, and the number worth quoting.
        gold = labeling.gold_labels(conn)
        gold_metrics = evaluate.evaluate(predictions, gold) if gold else None
        gold_block_recall = (
            evaluate.blocking_recall(candidate_sets, gold) if gold else None
        )

        conn.execute(
            """
            UPDATE er.resolution_run
               SET finished_at = now(), status = 'success',
                   mentions = %s, concepts = %s, candidate_pairs = %s,
                   full_pairs = %s, reduction_ratio = %s, matched = %s,
                   precision = %s, recall = %s, f1 = %s
             WHERE run_id = %s
            """,
            (
                stats["mentions"], stats["concepts"], stats["candidate_pairs"],
                stats["full_pairs"], stats["reduction_ratio"],
                sum(1 for v in predictions.values() if v),
                metrics.precision, metrics.recall, metrics.f1, run_id,
            ),
        )
        conn.commit()
    except Exception as exc:
        conn.execute(
            "UPDATE er.resolution_run SET finished_at = now(), status = 'failed', "
            "error = %s WHERE run_id = %s",
            (str(exc)[:2000], run_id),
        )
        conn.commit()
        raise

    return {
        "run_id": run_id,
        **stats,
        "blocking_recall": round(block_recall, 4),
        "metrics": metrics,
        "silver_size": len(silver),
        "gold_metrics": gold_metrics,
        "gold_size": len(gold),
        "gold_blocking_recall": (
            round(gold_block_recall, 4) if gold_block_recall is not None else None
        ),
        "predictions": predictions,
    }
