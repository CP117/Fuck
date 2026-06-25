"""
Phase 4a regression tests: multi-provider chain + real options-chain TTL cache.

These tests use unittest.mock to validate the cascade & cache behavior without
hitting the network on every CI run.
"""
from __future__ import annotations

from unittest.mock import patch

import pytest

from app.services.providers.base import run_quote_chain, provider_stats_snapshot, reset_provider_stats
from app.services.options_chain_service import (
    get_real_options_positioning,
    clear_cache,
    stats_snapshot,
)
from app.services.active_scan_pool import (
    update_pool_from_rows,
    active_scan_symbols,
    reset_pool,
)


# ---------------------------------------------------------------------------
# Multi-provider chain
# ---------------------------------------------------------------------------

def test_provider_chain_first_provider_resolves_all():
    reset_provider_stats()

    def primary(symbols, market):
        return {s: {'last_price': 100.0, 'previous_close': 99.0} for s in symbols}

    def secondary(symbols, market):
        raise AssertionError('secondary should not be called when primary covers all')

    out = run_quote_chain(['AAA', 'BBB'], 'stocks', [('primary', primary), ('secondary', secondary)])
    assert set(out.keys()) == {'AAA', 'BBB'}
    assert all(row['source'] == 'primary' for row in out.values())
    stats = provider_stats_snapshot()
    assert stats['primary']['calls'] == 1
    assert stats['primary']['hits'] == 1


def test_provider_chain_falls_through_on_partial_coverage():
    reset_provider_stats()

    def primary(symbols, market):
        return {'AAA': {'last_price': 1.0, 'previous_close': 1.0}}

    def secondary(symbols, market):
        # secondary should see only BBB (AAA already resolved)
        assert symbols == ['BBB']
        return {'BBB': {'last_price': 2.0, 'previous_close': 1.9}}

    out = run_quote_chain(['AAA', 'BBB'], 'stocks', [('primary', primary), ('secondary', secondary)])
    assert out['AAA']['source'] == 'primary'
    assert out['BBB']['source'] == 'secondary'


def test_provider_chain_skips_zero_price_rows():
    reset_provider_stats()

    def primary(symbols, market):
        return {s: {'last_price': 0, 'previous_close': 0} for s in symbols}

    def secondary(symbols, market):
        return {s: {'last_price': 50.0, 'previous_close': 49.0} for s in symbols}

    out = run_quote_chain(['AAA'], 'stocks', [('primary', primary), ('secondary', secondary)])
    assert out['AAA']['source'] == 'secondary'


def test_provider_chain_records_errors():
    reset_provider_stats()

    def primary(symbols, market):
        raise RuntimeError('boom')

    def secondary(symbols, market):
        return {s: {'last_price': 1.0, 'previous_close': 1.0} for s in symbols}

    out = run_quote_chain(['AAA'], 'stocks', [('primary', primary), ('secondary', secondary)])
    assert out['AAA']['source'] == 'secondary'
    stats = provider_stats_snapshot()
    assert stats['primary']['errors'] == 1


# ---------------------------------------------------------------------------
# Active scan pool
# ---------------------------------------------------------------------------

def test_active_scan_pool_tracks_top_n_by_score():
    reset_pool()
    rows = [
        {'symbol': 'AAA', 'final_score': 90.0},
        {'symbol': 'BBB', 'final_score': 80.0},
        {'symbol': 'CCC', 'final_score': 70.0},
        {'symbol': 'DDD', 'final_score': 10.0},
    ]
    update_pool_from_rows(rows, top_n=2)
    pool = set(active_scan_symbols())
    assert 'AAA' in pool
    assert 'BBB' in pool
    assert 'DDD' not in pool


# ---------------------------------------------------------------------------
# Options chain TTL cache
# ---------------------------------------------------------------------------

class _FakeChain:
    def __init__(self, calls_df, puts_df):
        self.calls = calls_df
        self.puts = puts_df


def _make_chain_data():
    import pandas as pd
    calls = pd.DataFrame({
        'strike': [95.0, 100.0, 105.0],
        'openInterest': [50, 200, 30],
        'volume': [10, 80, 5],
    })
    puts = pd.DataFrame({
        'strike': [95.0, 100.0, 105.0],
        'openInterest': [40, 60, 20],
        'volume': [5, 25, 5],
    })
    return calls, puts


def test_real_options_payload_has_real_chain_provenance(monkeypatch):
    clear_cache()
    calls, puts = _make_chain_data()

    class FakeTicker:
        def __init__(self, symbol):
            self.options = ['2026-06-20', '2026-07-18']

        def option_chain(self, expiry):
            return _FakeChain(calls, puts)

    monkeypatch.setattr('yfinance.Ticker', FakeTicker)
    # Phase 26.14: CBOE is the primary source. Force it to miss so this test
    # exercises the Yahoo fallback path (which is what this test was written
    # to cover). Without the patch, when run on a machine with real internet
    # access CBOE will succeed and we'd skip Yahoo entirely.
    from app.services.providers import cboe_options_provider as _cboe
    monkeypatch.setattr(_cboe, 'get_options_positioning', lambda *a, **kw: None)
    out = get_real_options_positioning('AAPL', last_price=100.0, max_expirations=2)
    assert out is not None
    assert out['provenance'] == 'real_chain'
    assert out['status'] == 'implemented'
    assert isinstance(out['gamma_level_label'], str)
    assert 'composite' in out
    assert 'put_call_ratio' in out['composite']
    assert out['expirations_used'] == 2


def test_real_options_cache_returns_within_ttl(monkeypatch):
    clear_cache()
    calls, puts = _make_chain_data()

    call_count = {'n': 0}

    class FakeTicker:
        def __init__(self, symbol):
            call_count['n'] += 1
            self.options = ['2026-06-20']

        def option_chain(self, expiry):
            return _FakeChain(calls, puts)

    monkeypatch.setattr('yfinance.Ticker', FakeTicker)
    # Phase 26.14: force CBOE to miss so the test runs through Yahoo as before.
    from app.services.providers import cboe_options_provider as _cboe
    monkeypatch.setattr(_cboe, 'get_options_positioning', lambda *a, **kw: None)
    a = get_real_options_positioning('MSFT', last_price=100.0)
    b = get_real_options_positioning('MSFT', last_price=100.0)
    assert a is not None and b is not None
    # Second call should be served from cache - only one Ticker instantiation
    assert call_count['n'] == 1
    stats = stats_snapshot()
    assert stats['cache_hits'] >= 1


def test_real_options_returns_none_when_no_expirations(monkeypatch):
    clear_cache()

    class FakeTicker:
        def __init__(self, symbol):
            self.options = []

        def option_chain(self, expiry):
            raise AssertionError('should not be reached')

    monkeypatch.setattr('yfinance.Ticker', FakeTicker)
    out = get_real_options_positioning('NOOPTS', last_price=100.0)
    assert out is None


def test_real_options_handles_yfinance_exception(monkeypatch):
    clear_cache()

    class FakeTicker:
        def __init__(self, symbol):
            raise RuntimeError('yfinance is down')

    monkeypatch.setattr('yfinance.Ticker', FakeTicker)
    out = get_real_options_positioning('CRASH', last_price=100.0)
    assert out is None  # contract: never raise, just return None
    stats = stats_snapshot()
    assert stats['errors'] >= 1


# ---------------------------------------------------------------------------
# Status route exposes new telemetry
# ---------------------------------------------------------------------------

def test_status_exposes_provider_options_pool_stats():
    from fastapi.testclient import TestClient
    from app.main import app
    client = TestClient(app)
    payload = client.get('/system/status?batch=0').json()
    assert 'provider_stats' in payload
    assert 'options_chain_stats' in payload
    assert 'active_scan_pool' in payload
    assert isinstance(payload['provider_stats'], dict)
    assert isinstance(payload['options_chain_stats'], dict)
    assert isinstance(payload['active_scan_pool'], dict)
    assert 'size' in payload['active_scan_pool']
