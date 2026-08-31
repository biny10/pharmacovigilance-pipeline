"""Command line entrypoint.

    python -m pv_pipeline init-db
    python -m pv_pipeline ingest --source all --limit 200
    python -m pv_pipeline stats
"""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import replace
from datetime import date, datetime

from . import db, ingest
from .config import Settings, load_drugs
from .er import mentions, resolve, vocabulary
from .logging_setup import configure_logging

log = logging.getLogger("pv_pipeline.cli")


def _parse_date(value: str) -> date:
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"expected YYYY-MM-DD, got {value!r}") from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pv_pipeline", description="Pharmacovigilance pipeline - Phase 1 batch ingestion"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init-db", help="create the raw schema (idempotent)")

    ing = sub.add_parser("ingest", help="pull upstream data into the raw layer")
    ing.add_argument(
        "--source",
        choices=["all", "openfda", "ctgov"],
        default="all",
        help="which upstream to pull (default: all)",
    )
    ing.add_argument(
        "--drugs",
        help="comma-separated override of the watchlist in config/drugs.txt",
    )
    ing.add_argument(
        "--limit",
        type=int,
        help="max records per drug per source (default: MAX_RECORDS_PER_DRUG)",
    )
    ing.add_argument(
        "--faers-since",
        type=_parse_date,
        help="only FAERS reports received on/after this date (YYYY-MM-DD)",
    )
    ing.add_argument(
        "--ctgov-since",
        help="only studies with lastUpdatePostDate on/after this date (YYYY-MM-DD)",
    )

    sub.add_parser("stats", help="print row counts and the run ledger")

    # ---- Phase 2 ----
    sub.add_parser("ingest-rxnorm", help="pull the RxNorm vocabulary from RxNav")
    sub.add_parser(
        "extract-mentions", help="lift distinct drug names out of the raw layer"
    )
    res = sub.add_parser("resolve", help="run entity resolution against RxNorm")
    res.add_argument("--threshold", type=float, help="min score to accept a link")
    res.add_argument("--max-candidates", type=int, help="cap candidates per mention")
    res.add_argument(
        "--min-shared", type=int, help="min shared block keys to be a candidate"
    )
    return parser


def cmd_stats(conn) -> None:
    counts = conn.execute(
        """
        SELECT 'openfda_drug_event' AS table, count(*) AS rows,
               min(receipt_date) AS earliest, max(receipt_date) AS latest
          FROM raw.openfda_drug_event
        UNION ALL
        SELECT 'clinicaltrials_study', count(*),
               min(last_update_post_date), max(last_update_post_date)
          FROM raw.clinicaltrials_study
        """
    ).fetchall()
    print("\nraw tables")
    print(f"  {'table':<24}{'rows':>10}  {'earliest':<12}{'latest':<12}")
    for name, rows, earliest, latest in counts:
        print(f"  {name:<24}{rows:>10}  {str(earliest or '-'):<12}{str(latest or '-'):<12}")

    runs = conn.execute(
        """
        SELECT source, runs, records_fetched, records_inserted, records_updated,
               http_requests, http_retries, successful_runs, last_run_at
          FROM raw.ingestion_summary ORDER BY source
        """
    ).fetchall()
    print("\ningestion runs")
    if not runs:
        print("  (none yet)")
    for r in runs:
        print(
            f"  {r[0]:<22} runs={r[1]:<4} fetched={r[2]:<8} inserted={r[3]:<8} "
            f"updated={r[4]:<7} http={r[5]:<6} retries={r[6]:<5} "
            f"ok={r[7]} last={r[8]:%Y-%m-%d %H:%M}"
        )

    distinct = conn.execute(
        """
        SELECT count(DISTINCT d ->> 'medicinalproduct')
          FROM raw.openfda_drug_event,
               LATERAL jsonb_array_elements(payload -> 'patient' -> 'drug') AS d
        """
    ).fetchone()
    if distinct and distinct[0]:
        print(f"\ndistinct free-text drug names in FAERS payloads: {distinct[0]}")
        print("(that is the Phase 2 entity resolution input set)")
    print()


def cmd_resolve(conn, settings: Settings) -> int:
    """Run the resolution pipeline and print the numbers that matter."""
    try:
        result = resolve.run_resolution(conn, settings)
    except NotImplementedError as exc:
        log.error("not implemented yet: %s", exc)
        log.error("see PHASE2.md - run `pytest -rx` for the remaining work")
        return 2

    metrics = result["metrics"]
    print("\nblocking")
    print(f"  mentions          {result['mentions']:>12,}")
    print(f"  concepts          {result['concepts']:>12,}")
    print(f"  full cross product{result['full_pairs']:>12,}")
    print(f"  candidate pairs   {result['candidate_pairs']:>12,}")
    print(f"  reduction ratio   {result['reduction_ratio']:>12.4%}")
    print(f"  blocking recall   {result['blocking_recall']:>12.4f}   <- ceiling on recall")

    print(f"\nresolution vs {result['gold_size']:,} FDA silver labels")
    print(f"  {metrics.format()}")
    print("\n(silver labels are FDA's own annotation and are themselves imperfect;")
    print(" hand-label a sample of the unannotated tail before quoting a headline F1)\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = Settings()
    configure_logging(settings.log_level)

    with db.connect(settings) as conn:
        if args.command == "init-db":
            db.apply_migrations(conn)
            log.info("schema ready at %s:%s/%s", settings.pg_host, settings.pg_port, settings.pg_db)
            return 0

        if args.command == "stats":
            cmd_stats(conn)
            return 0

        if args.command == "ingest-rxnorm":
            db.apply_migrations(conn)
            total = vocabulary.ingest_vocabulary(conn, settings)
            log.info("rxnorm vocabulary loaded concepts=%d", total)
            return 0

        if args.command == "extract-mentions":
            db.apply_migrations(conn)
            total = mentions.extract_mentions(conn)
            log.info("mentions extracted distinct=%d", total)
            return 0

        if args.command == "resolve":
            db.apply_migrations(conn)
            overrides = {
                k: v
                for k, v in (
                    ("er_match_threshold", args.threshold),
                    ("er_max_candidates", args.max_candidates),
                    ("er_min_shared_blocks", args.min_shared),
                )
                if v is not None
            }
            if overrides:
                settings = replace(settings, **overrides)
            return cmd_resolve(conn, settings)

        # ingest
        db.apply_migrations(conn)
        drugs = (
            [d.strip() for d in args.drugs.split(",") if d.strip()]
            if args.drugs
            else load_drugs()
        )
        if not drugs:
            log.error("no drugs to ingest")
            return 2

        failed = False
        if args.source in ("all", "openfda"):
            metrics = ingest.ingest_openfda(
                conn, settings, drugs, max_records_per_drug=args.limit, since=args.faers_since
            )
            failed |= bool(metrics.errors)
        if args.source in ("all", "ctgov"):
            metrics = ingest.ingest_clinicaltrials(
                conn,
                settings,
                drugs,
                max_records_per_term=args.limit,
                updated_since=args.ctgov_since,
            )
            failed |= bool(metrics.errors)

        cmd_stats(conn)
        return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
