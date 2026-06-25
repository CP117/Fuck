"""
Phase 1 POC test - "stop the line" suite.

Validates the non-negotiables from the Ultra Scanner instructional docs:

  1. Every result row passes through `normalize_result_row` and is contract-complete.
  2. The full row contract (REQUIRED_RESULT_KEYS) appears on every emitted row,
     under live, cache, preview, and last-known-good fallback conditions.
  3. Cache rows beat preview rows when cache exists.
  4. /search and /search/symbols return identical response shapes.
  5. /system/status exposes `defaulted_fields`, `last_known_good`, `failure_classes`.
  6. Last-known-good fallback returns `state="stale-ok"` after a forced
     upstream failure - never a 500.
  7. All 5 extended factor families are present in `factor_breakdown.market`
     for every row, including a usable `gamma_level_label` on options_positioning.
  8. The scanner_metrics flat projection contains every registry-defined key.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.scanner_metrics_registry import SCANNER_METRICS
from app.utils.normalize import REQUIRED_RESULT_KEYS, normalize_result_row, assert_contract_complete

client = TestClient(app)

EXTENDED_FAMILIES = (
    'trend_volume_delta',
    'institutional_confluence',
    'options_positioning',
    'institutional_order_block',
    'dark_pool_proxy',
)


# ---------------------------------------------------------------------------
# Normalization unit tests
# ---------------------------------------------------------------------------

def test_normalize_minimal_row_fills_all_required_keys():
    cooked = normalize_result_row({'symbol': 'AAPL'})
    for key in REQUIRED_RESULT_KEYS:
        assert key in cooked, f'normalize_result_row missed required key: {key}'
    assert_contract_complete(cooked)


def test_normalize_empty_dict_does_not_crash():
    cooked = normalize_result_row({})
    assert_contract_complete(cooked)
    market = (cooked.get('factor_breakdown') or {}).get('market') or {}
    for fam in EXTENDED_FAMILIES:
        assert fam in market, f'extended family missing on empty row: {fam}'
        assert 'score' in market[fam]
        assert 'bias' in market[fam]


def test_normalize_none_input():
    cooked = normalize_result_row(None)
    assert_contract_complete(cooked)


# ---------------------------------------------------------------------------
# /healthz + /system/status contract
# ---------------------------------------------------------------------------

def test_healthz_returns_ok():
    r = client.get('/healthz')
    assert r.status_code == 200
    assert r.json().get('ok') is True


def test_system_status_exposes_defaulted_fields_and_lkg():
    r = client.get('/system/status?batch=0')
    assert r.status_code == 200
    payload = r.json()
    for key in ('backend_ok', 'provider', 'cache', 'warmer', 'defaulted_fields',
                'last_known_good', 'failure_classes', 'state'):
        assert key in payload, f'/system/status missing {key}'
    assert 'rows_normalized' in payload['defaulted_fields']
    assert 'counts' in payload['defaulted_fields']
    assert 'batches_cached' in payload['last_known_good']


# ---------------------------------------------------------------------------
# /stocks/results contract under live conditions
# ---------------------------------------------------------------------------

def test_stocks_results_returns_200_with_full_contract():
    r = client.get('/stocks/results?batch=0&limit=5')
    assert r.status_code == 200
    payload = r.json()
    assert 'results' in payload
    assert len(payload['results']) > 0, 'expected at least one row'
    for row in payload['results']:
        for key in REQUIRED_RESULT_KEYS:
            assert key in row, f'row missing required key: {key}'
        market = (row.get('factor_breakdown') or {}).get('market') or {}
        for fam in EXTENDED_FAMILIES:
            assert fam in market, f'row missing factor family {fam}'
            assert 'score' in market[fam], f'family {fam} missing score'
            assert 'bias' in market[fam], f'family {fam} missing bias'
        # options_positioning must expose gamma_level_label (the prior KeyError)
        assert 'gamma_level_label' in market['options_positioning']
        assert isinstance(market['options_positioning']['gamma_level_label'], str)


def test_stocks_results_scanner_metrics_projection_complete():
    r = client.get('/stocks/results?batch=0&limit=3')
    payload = r.json()
    assert len(payload['results']) > 0
    for row in payload['results']:
        metrics = row.get('scanner_metrics')
        assert isinstance(metrics, dict)
        for key in SCANNER_METRICS:
            assert key in metrics, f'scanner_metrics missing registry key: {key}'


# ---------------------------------------------------------------------------
# /stocks/results sorting + filters
# ---------------------------------------------------------------------------

def test_stocks_results_sort_by_options_positioning_changes_order():
    r1 = client.get('/stocks/results?batch=0&limit=10&sort_by=options_positioning&sort_dir=desc')
    assert r1.status_code == 200
    rows = r1.json()['results']
    if len(rows) >= 2:
        scores = [row['scanner_metrics']['options_positioning'] for row in rows]
        assert scores == sorted(scores, reverse=True), 'options_positioning sort is not descending'


def test_stocks_results_filter_min_options_positioning():
    r = client.get('/stocks/results?batch=0&limit=25&min_options_positioning=70')
    assert r.status_code == 200
    for row in r.json()['results']:
        assert row['scanner_metrics']['options_positioning'] >= 70


# ---------------------------------------------------------------------------
# /search + /search/symbols parity
# ---------------------------------------------------------------------------

def test_search_route_parity_returns_identical_shape():
    a = client.get('/search?q=AA').json()
    b = client.get('/search/symbols?q=AA').json()
    assert set(a.keys()) == set(b.keys())
    assert a['query'] == b['query']
    assert len(a['results']) == len(b['results'])
    if a['results']:
        assert set(a['results'][0].keys()) == set(b['results'][0].keys())


# ---------------------------------------------------------------------------
# /stock/{symbol} - cache > preview ladder
# ---------------------------------------------------------------------------

def test_stock_detail_returns_normalized_row():
    r = client.get('/stock/AAPL')
    assert r.status_code == 200
    row = r.json()
    for key in REQUIRED_RESULT_KEYS:
        assert key in row, f'detail row missing required key: {key}'
    market = (row.get('factor_breakdown') or {}).get('market') or {}
    for fam in EXTENDED_FAMILIES:
        assert fam in market, f'detail row missing factor family {fam}'


def test_cache_preferred_over_preview_when_cache_present():
    """When a cached quote exists for AAPL, the detail route must use it
    instead of returning a synthetic preview row."""
    from app.services.quote_cache import save_quote, get_cached_quote, cached_quote_is_usable
    from app.utils.time import utcnowiso
    save_quote('AAPL', {
        'last_price': 199.99,
        'previous_close': 198.00,
        'captured_at_utc': utcnowiso(),
        'source': 'yfinance',
    })
    cached = get_cached_quote('AAPL')
    assert cached is not None and cached_quote_is_usable(cached)
    # If live is unavailable, detail must come from cache - never preview
    r = client.get('/stock/AAPL?force_live=false')
    row = r.json()
    assert row['preview_only'] is False, 'detail row should not be preview when cache exists'
    assert row['data_source'] in (
        'cache', 'cache-detail', 'yfinance', 'yfinance-detail', 'yfinance-fast', 'yfinance-1m'
    )


# ---------------------------------------------------------------------------
# Last-known-good fallback on forced upstream failure
# ---------------------------------------------------------------------------

def test_last_known_good_serves_after_assembly_failure(monkeypatch):
    """Force an assembly error and confirm /stocks/results returns the last
    valid normalized payload with state='stale-ok' instead of a 500."""
    # Warm the LKG cache first
    r0 = client.get('/stocks/results?batch=0&limit=3')
    assert r0.status_code == 200
    assert r0.json()['state'] == 'ok'

    # Now monkeypatch the scoring pipeline to blow up
    import app.services.result_store as result_store

    def explode(*_args, **_kwargs):
        raise RuntimeError('forced failure for lkg test')

    monkeypatch.setattr(result_store, 'score_symbol_rows', explode)

    r1 = client.get('/stocks/results?batch=0&limit=3')
    assert r1.status_code == 200, 'must never 500 even on assembly failure'
    payload = r1.json()
    assert payload['state'] == 'stale-ok', f'expected stale-ok, got {payload["state"]}'
    assert len(payload['results']) > 0, 'LKG should re-serve last good rows'
    for row in payload['results']:
        # Contract still complete on stale-ok rows
        for key in REQUIRED_RESULT_KEYS:
            assert key in row
        assert row['state'] == 'stale-ok'
        assert row.get('lkg_fallback') is True


def test_status_records_failure_after_assembly_blowup(monkeypatch):
    import app.services.result_store as result_store
    monkeypatch.setattr(result_store, 'score_symbol_rows',
                        lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError('boom')))
    client.get('/stocks/results?batch=1&limit=3')  # batch 1 has no LKG yet
    status = client.get('/system/status?batch=1').json()
    assert 'failure_classes' in status
    # assembly failure should be classified
    assert status['failure_classes'].get('assembly', 0) >= 1
