"""Retry-After parsing and limiter edge cases."""

from __future__ import annotations

import pytest

from tikstractormf.rate_limit import BatchCooldownLimiter, parse_retry_after


def test_parse_retry_after_seconds():
    assert parse_retry_after({"Retry-After": "120"}) == 120.0
    assert parse_retry_after({"retry-after": " 60 "}) == 60.0


def test_parse_retry_after_accepts_http_date(monkeypatch):
    monkeypatch.setattr("tikstractormf.rate_limit.time.time", lambda: 784111700.0)
    value = parse_retry_after({"Retry-After": "Sun, 06 Nov 1994 08:49:37 GMT"})
    assert value == 77.0


def test_parse_retry_after_clamps_negative_and_huge_values(monkeypatch):
    monkeypatch.setattr("tikstractormf.rate_limit.time.time", lambda: 784111700.0)
    assert parse_retry_after({"Retry-After": "-5"}) == 0.0
    assert parse_retry_after({"Retry-After": "999999999"}) == 3600.0
    assert parse_retry_after({"Retry-After": "Thu, 01 Jan 1970 00:00:00 GMT"}) == 0.0


@pytest.mark.parametrize("headers", [
    {},
    {"Retry-After": ""},
    {"Retry-After": "not-a-date"},
    {"Retry-After": "nan"},
    {"Retry-After": "1" * 100},
])
def test_parse_retry_after_missing_or_invalid_returns_none(headers):
    assert parse_retry_after(headers) is None


@pytest.mark.parametrize("batch_size", [0, -5])
def test_batch_limiter_non_positive_batch_size_is_safe(batch_size, monkeypatch):
    sleeps = []
    monkeypatch.setattr("tikstractormf.rate_limit.time.sleep", sleeps.append)
    limiter = BatchCooldownLimiter(
        cooldown_ms=0, batch_size=batch_size, batch_cooldown_ms=1000, jitter=0,
    )
    for _ in range(10):
        limiter.increment()
    assert sleeps == []
