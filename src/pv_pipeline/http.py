"""HTTP client with client-side rate limiting and retry/backoff.

Both upstreams will hand you a 429 if you ask nicely enough, so there are two
layers of defense:

1. A token-bucket limiter that keeps us *under* the documented request budget
   (openFDA: 40/min anonymous, 240/min with a key) before we ever send.
2. Exponential backoff with full jitter on the failures that are worth
   retrying — 429, 5xx, and transport errors. ``Retry-After`` wins when the
   server sends one, because the server knows better than our exponent does.

4xx other than 429 are *not* retried: a malformed query does not get better
by being asked five more times.
"""

from __future__ import annotations

import logging
import random
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

import requests

log = logging.getLogger(__name__)

RETRYABLE_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504})
RETRYABLE_EXCEPTIONS = (
    requests.exceptions.ConnectionError,
    requests.exceptions.Timeout,
    requests.exceptions.ChunkedEncodingError,
)


class HttpError(RuntimeError):
    """Raised when a request fails and is out of retries."""

    def __init__(self, message: str, *, status: int | None = None, url: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.url = url


class RateLimiter:
    """Sliding-window limiter: at most ``max_per_minute`` requests per 60s."""

    def __init__(self, max_per_minute: int) -> None:
        if max_per_minute <= 0:
            raise ValueError("max_per_minute must be positive")
        self.max_per_minute = max_per_minute
        self._window: deque[float] = deque()
        self._lock = threading.Lock()

    def acquire(self, *, _sleep=time.sleep, _now=time.monotonic) -> float:
        """Block until a request slot is free. Returns seconds waited."""
        waited = 0.0
        while True:
            with self._lock:
                now = _now()
                while self._window and now - self._window[0] >= 60.0:
                    self._window.popleft()
                if len(self._window) < self.max_per_minute:
                    self._window.append(now)
                    return waited
                sleep_for = 60.0 - (now - self._window[0]) + 0.01
            log.debug("rate_limit sleep=%.2fs limit=%d/min", sleep_for, self.max_per_minute)
            _sleep(sleep_for)
            waited += sleep_for


@dataclass
class RetryPolicy:
    max_attempts: int = 5
    base_delay: float = 1.0
    max_delay: float = 60.0
    # Cap on how long we will honor a server's Retry-After before giving up.
    max_retry_after: float = 120.0

    def delay_for(self, attempt: int, retry_after: float | None = None) -> float:
        """Full-jitter exponential backoff, unless the server told us better."""
        if retry_after is not None:
            return min(retry_after, self.max_retry_after)
        ceiling = min(self.max_delay, self.base_delay * (2 ** (attempt - 1)))
        return random.uniform(0.0, ceiling)


@dataclass
class HttpStats:
    requests: int = 0
    retries: int = 0
    rate_limit_sleep_s: float = 0.0
    status_counts: dict[int, int] = field(default_factory=dict)

    def record_status(self, status: int) -> None:
        self.status_counts[status] = self.status_counts.get(status, 0) + 1


def _parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None  # HTTP-date form; our exponential backoff is fine here.


class HttpClient:
    """Thin JSON-over-HTTP client. One instance per upstream."""

    def __init__(
        self,
        *,
        rate_limit_per_min: int,
        user_agent: str = "pharmacovigilance-pipeline/0.1 (+https://github.com/)",
        timeout: float = 30.0,
        retry: RetryPolicy | None = None,
        session: requests.Session | None = None,
    ) -> None:
        self.limiter = RateLimiter(rate_limit_per_min)
        self.timeout = timeout
        self.retry = retry or RetryPolicy()
        self.stats = HttpStats()
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": user_agent, "Accept": "application/json"})

    def get_json(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        *,
        none_on_404: bool = False,
    ) -> dict[str, Any] | None:
        """GET and parse JSON, retrying transient failures.

        ``none_on_404`` exists because openFDA answers "your search matched
        nothing" with a 404 rather than an empty result set.
        """
        last_error: Exception | None = None

        for attempt in range(1, self.retry.max_attempts + 1):
            self.stats.rate_limit_sleep_s += self.limiter.acquire()
            self.stats.requests += 1
            try:
                response = self.session.get(url, params=params, timeout=self.timeout)
            except RETRYABLE_EXCEPTIONS as exc:
                last_error = exc
                if attempt == self.retry.max_attempts:
                    break
                self._sleep_before_retry(attempt, None, url, f"{type(exc).__name__}: {exc}")
                continue

            self.stats.record_status(response.status_code)

            if response.status_code == 404 and none_on_404:
                log.debug("http 404 treated as empty url=%s params=%s", url, params)
                return None

            if response.status_code in RETRYABLE_STATUS:
                last_error = HttpError(
                    f"HTTP {response.status_code}", status=response.status_code, url=url
                )
                if attempt == self.retry.max_attempts:
                    break
                self._sleep_before_retry(
                    attempt,
                    _parse_retry_after(response.headers.get("Retry-After")),
                    url,
                    f"HTTP {response.status_code}",
                )
                continue

            if not response.ok:
                raise HttpError(
                    f"HTTP {response.status_code} for {url}: {response.text[:300]}",
                    status=response.status_code,
                    url=url,
                )

            try:
                return response.json()
            except ValueError as exc:
                # Truncated/garbled body — worth one more shot.
                last_error = exc
                if attempt == self.retry.max_attempts:
                    break
                self._sleep_before_retry(attempt, None, url, "invalid JSON body")
                continue

        raise HttpError(
            f"giving up on {url} after {self.retry.max_attempts} attempts: {last_error}",
            status=getattr(last_error, "status", None),
            url=url,
        )

    def _sleep_before_retry(
        self, attempt: int, retry_after: float | None, url: str, reason: str
    ) -> None:
        delay = self.retry.delay_for(attempt, retry_after)
        self.stats.retries += 1
        log.warning(
            "retrying attempt=%d/%d delay=%.2fs reason=%s url=%s",
            attempt,
            self.retry.max_attempts,
            delay,
            reason,
            url,
        )
        time.sleep(delay)

    def close(self) -> None:
        self.session.close()

    def __enter__(self) -> HttpClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
