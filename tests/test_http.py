import pytest
import requests
import responses

from pv_pipeline.http import (
    HttpClient,
    HttpError,
    RateLimiter,
    RetryPolicy,
    _parse_retry_after,
)


@pytest.fixture(autouse=True)
def no_real_sleep(monkeypatch):
    """Backoff is under test; waiting for it is not."""
    monkeypatch.setattr("pv_pipeline.http.time.sleep", lambda _s: None)


def make_client(**kwargs) -> HttpClient:
    kwargs.setdefault("rate_limit_per_min", 10_000)
    kwargs.setdefault("retry", RetryPolicy(max_attempts=3, base_delay=0.0, max_delay=0.0))
    return HttpClient(**kwargs)


# ---------------------------------------------------------------------------
# Rate limiter
# ---------------------------------------------------------------------------
def test_rate_limiter_allows_up_to_budget_without_sleeping():
    limiter = RateLimiter(3)
    clock = [1000.0]
    slept = []
    for _ in range(3):
        assert limiter.acquire(_sleep=slept.append, _now=lambda: clock[0]) == 0.0
    assert slept == []


def test_rate_limiter_blocks_when_budget_exhausted():
    limiter = RateLimiter(2)
    clock = [1000.0]

    def fake_sleep(seconds):
        clock[0] += seconds

    now = lambda: clock[0]  # noqa: E731
    limiter.acquire(_sleep=fake_sleep, _now=now)
    limiter.acquire(_sleep=fake_sleep, _now=now)

    waited = limiter.acquire(_sleep=fake_sleep, _now=now)
    assert waited > 59.0  # had to wait out the window


def test_rate_limiter_window_slides():
    limiter = RateLimiter(2)
    clock = [1000.0]
    now = lambda: clock[0]  # noqa: E731
    limiter.acquire(_sleep=lambda s: None, _now=now)
    limiter.acquire(_sleep=lambda s: None, _now=now)
    clock[0] += 61.0  # both prior requests aged out
    assert limiter.acquire(_sleep=lambda s: None, _now=now) == 0.0


def test_rate_limiter_rejects_nonsense_budget():
    with pytest.raises(ValueError):
        RateLimiter(0)


# ---------------------------------------------------------------------------
# Retry policy
# ---------------------------------------------------------------------------
def test_backoff_ceiling_grows_exponentially():
    policy = RetryPolicy(base_delay=1.0, max_delay=100.0)
    samples = [max(policy.delay_for(attempt) for _ in range(50)) for attempt in (1, 2, 3, 4)]
    assert samples[0] <= 1.0
    assert samples[3] <= 8.0
    assert samples[3] > samples[0]  # jittered, but the ceiling clearly grows


def test_backoff_respects_max_delay():
    policy = RetryPolicy(base_delay=1.0, max_delay=5.0)
    assert all(policy.delay_for(20) <= 5.0 for _ in range(50))


def test_retry_after_overrides_backoff_but_is_capped():
    policy = RetryPolicy(base_delay=1.0, max_retry_after=30.0)
    assert policy.delay_for(1, retry_after=7.0) == 7.0
    assert policy.delay_for(1, retry_after=9999.0) == 30.0


def test_parse_retry_after():
    assert _parse_retry_after("12") == 12.0
    assert _parse_retry_after(None) is None
    assert _parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT") is None


# ---------------------------------------------------------------------------
# Client behavior
# ---------------------------------------------------------------------------
@responses.activate
def test_returns_parsed_json():
    responses.add(responses.GET, "https://example.test/x", json={"ok": True}, status=200)
    assert make_client().get_json("https://example.test/x") == {"ok": True}


@responses.activate
def test_retries_429_then_succeeds():
    responses.add(
        responses.GET, "https://example.test/x", status=429, headers={"Retry-After": "1"}
    )
    responses.add(responses.GET, "https://example.test/x", json={"ok": 1}, status=200)

    client = make_client()
    assert client.get_json("https://example.test/x") == {"ok": 1}
    assert client.stats.requests == 2
    assert client.stats.retries == 1


@responses.activate
def test_retries_5xx_then_gives_up():
    for _ in range(3):
        responses.add(responses.GET, "https://example.test/x", status=503)

    client = make_client()
    with pytest.raises(HttpError) as exc:
        client.get_json("https://example.test/x")
    assert "after 3 attempts" in str(exc.value)
    assert client.stats.requests == 3
    assert client.stats.retries == 2


@responses.activate
def test_does_not_retry_client_errors():
    responses.add(responses.GET, "https://example.test/x", status=400, body="bad query")

    client = make_client()
    with pytest.raises(HttpError) as exc:
        client.get_json("https://example.test/x")
    assert exc.value.status == 400
    assert client.stats.requests == 1  # asking again would not help


@responses.activate
def test_404_is_empty_when_source_uses_it_that_way():
    """openFDA answers a zero-match search with 404."""
    responses.add(responses.GET, "https://example.test/x", status=404)
    assert make_client().get_json("https://example.test/x", none_on_404=True) is None


@responses.activate
def test_404_is_an_error_by_default():
    responses.add(responses.GET, "https://example.test/x", status=404)
    with pytest.raises(HttpError):
        make_client().get_json("https://example.test/x")


@responses.activate
def test_retries_transport_errors():
    responses.add(
        responses.GET,
        "https://example.test/x",
        body=requests.exceptions.ConnectionError("reset by peer"),
    )
    responses.add(responses.GET, "https://example.test/x", json={"ok": 1}, status=200)

    client = make_client()
    assert client.get_json("https://example.test/x") == {"ok": 1}
    assert client.stats.retries == 1


@responses.activate
def test_retries_truncated_json_body():
    responses.add(responses.GET, "https://example.test/x", body="{not json", status=200)
    responses.add(responses.GET, "https://example.test/x", json={"ok": 1}, status=200)

    client = make_client()
    assert client.get_json("https://example.test/x") == {"ok": 1}
