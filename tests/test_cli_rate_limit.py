"""CLI help and rate-limit default regressions (text only, flags unchanged)."""

from __future__ import annotations

from typer.testing import CliRunner

from tikstractormf import cli
from tikstractormf.client import Tiktokscraper
from tikstractormf.rate_limit import (
    DEFAULT_BATCH_COOLDOWN_MS,
    DEFAULT_COOLDOWN_MS,
    BatchCooldownLimiter,
)


def test_cli_help_describes_actual_rate_limit_defaults():
    result = CliRunner().invoke(cli.app, ["--help"])
    assert result.exit_code == 0, result.output
    # Rich wraps help columns with box borders; strip those before comparing.
    help_text = " ".join(result.output.replace("│", " ").split())

    assert "--impersonate" in help_text
    assert "TLS impersonation target for curl_cffi (default: chrome)" in help_text
    assert "Cooldown between downloads ms (default 8000)" in help_text
    assert "Cooldown after every 50 downloads ms (default 180000)" in help_text
    assert "Requests/s for item_list API (default 2.0)" in help_text
    assert "every 100 downloads" not in help_text
    assert "120000" not in help_text


def test_facade_defaults_match_constants():
    import inspect

    parameters = inspect.signature(Tiktokscraper).parameters
    assert parameters["cooldown_ms"].default == DEFAULT_COOLDOWN_MS
    assert parameters["cooldown_after_100_ms"].default == DEFAULT_BATCH_COOLDOWN_MS
    assert parameters["rps"].default == 2.0
    # Build the facade offline; inspect the limiter and config values directly.
    with Tiktokscraper({}, impersonate=None, rate_limit=False) as scraper:
        assert scraper.download_limiter.batch_size == 50
        assert scraper.download_limiter.batch_cooldown_ms == 0
        assert scraper.api.rate_limit_config.cooldown_ms == DEFAULT_COOLDOWN_MS
        assert (
            scraper.api.rate_limit_config.cooldown_after_100_ms
            == DEFAULT_BATCH_COOLDOWN_MS
        )
        assert scraper.api.rate_limit_config.rps == 2.0


def test_facade_batch_cooldown_triggers_at_50(monkeypatch):
    sleeps = []
    monkeypatch.setattr("tikstractormf.rate_limit.time.sleep", sleeps.append)
    monkeypatch.setattr("tikstractormf.rate_limit.random.uniform", lambda _a, _b: 0)
    with Tiktokscraper({}, impersonate=None) as scraper:
        limiter = scraper.download_limiter
        for _ in range(49):
            limiter.increment()
        assert sleeps == []
        limiter.increment()
        assert len(sleeps) == 1
        assert sleeps[0] == 180.0


def test_batch_limiter_standalone_keeps_historical_defaults():
    limiter = BatchCooldownLimiter()
    assert limiter.cooldown_ms == 2000
    assert limiter.batch_size == 100
    assert limiter.batch_cooldown_ms == 120000
