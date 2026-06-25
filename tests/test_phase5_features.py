"""
Phase 5 tests: per-zone reaction probabilities, backtest harness,
manual refresh, user-added symbols, and NASDAQ merge.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.reaction_clustering_service import compute_reaction_map
from app.services.volume_sentiment import compute_volume_sentiment
from app.services.universe_extras import (
    add_user_symbol,
    get_user_added,
    remove_user_symbol,
)
from app.services.universe_service import bust_universe_cache, load_universe
from app.services.quote_cache import save_quote, get_cached_quote, invalidate_quote
from app.services.backtest_service import run_backtest
from app.utils.time import utcnowiso


client = TestClient(app)


def _make_history(closes, volumes=None):
    n = len(closes)
    volumes = volumes or [1_000_000] * n
    opens = [closes[0]] + closes[:-1]
    highs = [max(o, c) * 1.01 for o, c in zip(opens, closes)]
    lows = [min(o, c) * 0.99 for o, c in zip(opens, closes)]
    return pd.DataFrame({
        'Open': opens, 'High': highs, 'Low': lows,
        'Close': closes, 'Volume': volumes,
    })


# ---------------------------------------------------------------------------
# Phase 5-1: per-zone reaction probabilities
# ---------------------------------------------------------------------------

def test_reaction_map_zones_each_have_classification():
    closes = []
    for _ in range(6):
        closes.extend([95, 100, 105, 110, 105, 100, 95])
    df = _make_history(closes)
    vs = compute_volume_sentiment(df)
    rmap = compute_reaction_map('OSCIL', last_price=100.0, hist=df, volume_sentiment=vs)
    assert rmap['status'] == 'implemented'
    zones = rmap['zones']
    assert len(zones) >= 1
    for z in zones:
        for key in ('classification', 'propel_probability', 'reject_probability',
                    'chop_probability', 'volume_alignment'):
            assert key in z, f'zone missing {key}'
        assert z['classification'] in ('PROPEL', 'REJECT', 'CHOP', 'NEUTRAL')
        total = z['propel_probability'] + z['reject_probability'] + z['chop_probability']
        assert abs(total - 1.0) < 0.01


def test_reaction_map_zones_independent_classifications():
    """Different zones should be allowed to carry different classifications."""
    closes = []
    for _ in range(4):
        closes.extend([95, 100, 105, 110, 105, 100, 95])
    df = _make_history(closes)
    vs = compute_volume_sentiment(df)
    rmap = compute_reaction_map('OSCIL', last_price=98.0, hist=df, volume_sentiment=vs)
    classifications = {z['classification'] for z in rmap['zones']}
    # Not strict on which labels appear, but at least one valid label per zone
    assert classifications <= {'PROPEL', 'REJECT', 'CHOP', 'NEUTRAL'}


# ---------------------------------------------------------------------------
# Phase 5-2: backtest harness
# ---------------------------------------------------------------------------

def test_backtest_unavailable_with_no_history(monkeypatch):
    from app.services import backtest_service
    monkeypatch.setattr(backtest_service, 'get_daily_history', lambda sym: None)
    result = run_backtest('NOHIST', lookback_bars=180, warmup_bars=30, forward_bars=5)
    assert result['status'] == 'unavailable'
    assert result['reason'] == 'no_history'


def test_backtest_unavailable_with_short_history(monkeypatch):
    from app.services import backtest_service
    short = _make_history([100.0] * 10)
    monkeypatch.setattr(backtest_service, 'get_daily_history', lambda sym: short)
    result = run_backtest('SHORT', lookback_bars=180, warmup_bars=30, forward_bars=5)
    assert result['status'] == 'unavailable'
    assert result['reason'] == 'insufficient_bars'


def test_backtest_runs_and_returns_metrics(monkeypatch):
    from app.services import backtest_service
    # 120 bars of oscillating prices so the classifier has zones to evaluate
    closes = []
    for i in range(20):
        closes.extend([95, 100, 105, 110, 105, 100])
    df = _make_history(closes)
    monkeypatch.setattr(backtest_service, 'get_daily_history', lambda sym: df)
    result = run_backtest('OSCIL', lookback_bars=120, warmup_bars=30, forward_bars=5)
    assert result['status'] == 'implemented'
    assert result['symbol'] == 'OSCIL'
    assert result['total_predictions'] >= 1
    assert 0.0 <= result['hit_rate'] <= 1.0
    cm = result['confusion_matrix']
    assert set(cm.keys()) == {'PROPEL', 'REJECT', 'CHOP', 'NEUTRAL'}
    assert 'per_class' in result
    for label in ('PROPEL', 'REJECT', 'CHOP'):
        assert label in result['per_class']
        assert 'precision' in result['per_class'][label]


def test_backtest_endpoint_works(monkeypatch):
    from app.services import backtest_service
    closes = []
    for i in range(20):
        closes.extend([95, 100, 105, 110, 105, 100])
    df = _make_history(closes)
    monkeypatch.setattr(backtest_service, 'get_daily_history', lambda sym: df)
    r = client.get('/backtest/AAPL?lookback=120&forward_bars=5')
    assert r.status_code == 200
    payload = r.json()
    assert payload['status'] == 'implemented'
    assert 'hit_rate' in payload


# ---------------------------------------------------------------------------
# Phase 5-3: manual refresh
# ---------------------------------------------------------------------------

def test_manual_refresh_returns_fresh_row():
    # Seed a stale-ish cached quote, then call refresh.  The route must
    # invalidate the cache and re-fetch (live or cache miss path).
    save_quote('AAPL', {
        'last_price': 100.0, 'previous_close': 99.0,
        'captured_at_utc': utcnowiso(), 'source': 'yfinance',
    })
    assert get_cached_quote('AAPL') is not None
    r = client.post('/stock/AAPL/refresh')
    assert r.status_code == 200, r.text
    row = r.json()
    # Required contract still holds
    for key in ('symbol', 'final_score', 'factor_breakdown',
                'as_of_utc', 'age_seconds', 'data_source', 'state'):
        assert key in row
    assert row['symbol'] == 'AAPL'


def test_invalidate_quote_returns_true_when_present_false_otherwise():
    save_quote('TESTSYM', {'last_price': 1.0, 'previous_close': 1.0,
                            'captured_at_utc': utcnowiso(), 'source': 'yfinance'})
    assert invalidate_quote('TESTSYM') is True
    assert invalidate_quote('TESTSYM') is False  # already gone
    assert invalidate_quote('') is False


# ---------------------------------------------------------------------------
# Phase 5-4: user-added symbols
# ---------------------------------------------------------------------------

def test_add_remove_user_symbol_persists_and_appears_in_universe():
    # Cleanup first
    remove_user_symbol('TESTSYM')
    bust_universe_cache()
    universe_before = load_universe('stocks')
    syms_before = {r['symbol'] for r in universe_before}
    assert 'TESTSYM' not in syms_before

    result = add_user_symbol('TESTSYM', name='Test Symbol', exchange='USER_ADDED')
    assert result['ok']
    assert result['reason'] == 'added'

    bust_universe_cache()
    universe_after = load_universe('stocks')
    syms_after = {r['symbol'] for r in universe_after}
    assert 'TESTSYM' in syms_after

    # Idempotent re-add
    again = add_user_symbol('TESTSYM')
    assert again['ok']
    assert again['reason'] == 'already_present'

    # Remove
    removed = remove_user_symbol('TESTSYM')
    assert removed['ok']
    bust_universe_cache()
    syms_final = {r['symbol'] for r in load_universe('stocks')}
    assert 'TESTSYM' not in syms_final


def test_universe_add_remove_routes():
    remove_user_symbol('RTEST')
    r1 = client.post('/universe/add', json={'symbol': 'RTEST', 'name': 'Route Test'})
    assert r1.status_code == 200
    assert r1.json()['ok']
    r2 = client.get('/universe/added')
    assert r2.status_code == 200
    syms = {s['symbol'] for s in r2.json()['symbols']}
    assert 'RTEST' in syms
    r3 = client.delete('/universe/remove/RTEST')
    assert r3.status_code == 200
    assert r3.json()['ok']
    r4 = client.delete('/universe/remove/RTEST')
    assert r4.status_code == 404


def test_universe_add_rejects_empty():
    r = client.post('/universe/add', json={'symbol': '  '})
    assert r.status_code == 400


# ---------------------------------------------------------------------------
# Phase 5-5: NASDAQ refresh integration (mocked HTTP)
# ---------------------------------------------------------------------------

def test_nasdaq_refresh_route_handles_failure_gracefully(monkeypatch):
    from app.services import universe_extras

    class FakeRes:
        status_code = 500
        text = ''

    monkeypatch.setattr(universe_extras.requests, 'get', lambda *a, **k: FakeRes())
    r = client.post('/universe/refresh-nasdaq?force=true')
    assert r.status_code == 200
    payload = r.json()
    # Total failure but route returns 200 with a structured payload
    assert payload['ok'] is False or payload['count'] == 0


# ---------------------------------------------------------------------------
# Phase 5-6: regression check - existing contract still complete with all
# the Phase 5 wiring in place.
# ---------------------------------------------------------------------------

def test_results_contract_still_complete_after_phase5():
    r = client.get('/stocks/results?batch=0&limit=5')
    assert r.status_code == 200
    rows = r.json()['results']
    assert len(rows) > 0
    from app.utils.normalize import REQUIRED_RESULT_KEYS
    for row in rows:
        for key in REQUIRED_RESULT_KEYS:
            assert key in row, f'row missing {key}'
        market = (row.get('factor_breakdown') or {}).get('market', {})
        for fam in ('trend_volume_delta', 'institutional_confluence',
                    'options_positioning', 'institutional_order_block',
                    'dark_pool_proxy', 'volume_sentiment', 'reaction_map'):
            assert fam in market, f'row missing factor family {fam}'
