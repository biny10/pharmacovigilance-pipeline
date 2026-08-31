"""Runtime configuration, loaded from environment / .env."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DRUG_FILE = REPO_ROOT / "config" / "drugs.txt"
SQL_DIR = REPO_ROOT / "sql"

load_dotenv(REPO_ROOT / ".env")


def _int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:  # pragma: no cover - operator error
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc


@dataclass(frozen=True)
class Settings:
    # Postgres
    pg_host: str = field(default_factory=lambda: os.getenv("POSTGRES_HOST", "localhost"))
    pg_port: int = field(default_factory=lambda: _int("POSTGRES_PORT", 5432))
    pg_db: str = field(default_factory=lambda: os.getenv("POSTGRES_DB", "pharmacovigilance"))
    pg_user: str = field(default_factory=lambda: os.getenv("POSTGRES_USER", "pv"))
    pg_password: str = field(default_factory=lambda: os.getenv("POSTGRES_PASSWORD", "pv_local_dev"))

    # openFDA
    openfda_api_key: str | None = field(
        default_factory=lambda: os.getenv("OPENFDA_API_KEY", "").strip() or None
    )
    openfda_rate_limit_per_min: int = field(
        default_factory=lambda: _int("OPENFDA_RATE_LIMIT_PER_MIN", 40)
    )

    # ClinicalTrials.gov
    ctgov_rate_limit_per_min: int = field(
        default_factory=lambda: _int("CTGOV_RATE_LIMIT_PER_MIN", 60)
    )
    ctgov_updated_since: str = field(
        default_factory=lambda: os.getenv("CTGOV_UPDATED_SINCE", "2024-01-01")
    )

    # RxNav / RxNorm (Phase 2). No key required; this is politeness.
    rxnorm_rate_limit_per_min: int = field(
        default_factory=lambda: _int("RXNORM_RATE_LIMIT_PER_MIN", 20)
    )

    # Entity resolution knobs
    er_match_threshold: float = field(
        default_factory=lambda: float(os.getenv("ER_MATCH_THRESHOLD", "0.85"))
    )
    er_max_candidates: int = field(
        default_factory=lambda: _int("ER_MAX_CANDIDATES", 50)
    )
    er_min_shared_blocks: int = field(
        default_factory=lambda: _int("ER_MIN_SHARED_BLOCKS", 2)
    )

    # Ingestion
    max_records_per_drug: int = field(default_factory=lambda: _int("MAX_RECORDS_PER_DRUG", 1000))
    log_level: str = field(default_factory=lambda: os.getenv("LOG_LEVEL", "INFO").upper())

    @property
    def dsn(self) -> str:
        return (
            f"postgresql://{self.pg_user}:{self.pg_password}"
            f"@{self.pg_host}:{self.pg_port}/{self.pg_db}"
        )

    @property
    def effective_openfda_rate(self) -> int:
        """openFDA allows 240 req/min with a key, 40 without."""
        if self.openfda_api_key:
            return max(self.openfda_rate_limit_per_min, 240)
        return min(self.openfda_rate_limit_per_min, 40)


def load_drugs(path: Path | None = None) -> list[str]:
    """Read the drug watchlist, skipping blanks and comments."""
    path = path or DEFAULT_DRUG_FILE
    drugs: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            drugs.append(line)
    return drugs
