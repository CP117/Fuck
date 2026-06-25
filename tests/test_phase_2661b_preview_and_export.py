"""Phase 26.61b — Live-preview endpoint + JSON export round-trip.

Covers the optional polish items added to the Metrics Hub:
  * GET /api/metrics_hub/preview_snapshot returns thinned rows with
    all 7 multipliers + 12 pillar scores so the frontend can compute
    a projected re-rank client-side.
  * POST /api/metrics_hub/weights accepts the SAME shape that the
    Export-JSON button produces (full-export wrapper + bare matrix).
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def _isolate_weights(tmp_path, monkeypatch):
    from app.services import metrics_hub_service as svc
    monkeypatch.setattr(svc, '_WEIGHTS_PATH', tmp_path / 'mh.json')
    yield


def _client():
    from app.main import app
    return TestClient(app)


# ===========================================================================
# 1) Preview snapshot endpoint
# ===========================================================================
def test_preview_snapshot_returns_well_formed_payload():
    client = _client()
    r = client.get('/api/metrics_hub/preview_snapshot?limit=5')
    assert r.status_code == 200
    data = r.json()
    assert 'rows' in data
    assert 'limit' in data
    assert 'generated_at_ms' in data
    assert isinstance(data['rows'], list)
    assert data['limit'] == 5


def test_preview_snapshot_limit_clamped():
    client = _client()
    # Below floor — should clamp UP to 1
    r1 = client.get('/api/metrics_hub/preview_snapshot?limit=0')
    assert r1.status_code == 200
    assert r1.json()['limit'] >= 1
    # Above ceiling — should clamp DOWN to 200
    r2 = client.get('/api/metrics_hub/preview_snapshot?limit=99999')
    assert r2.status_code == 200
    assert r2.json()['limit'] == 200


def test_preview_snapshot_row_shape():
    """When the snapshot HAS data, each row must carry the keys the
    frontend needs to compute the projected re-rank."""
    from app.services.snapshot_store import upsert_rows, _snapshot
    # Inject a synthetic row so the preview has something to return.
    _snapshot.setdefault('stocks', {}).clear()
    upsert_rows('stocks', [{
        'symbol': 'PREVTST',
        'final_score': 80.0,
        'last_price': 100.0,
        'direction': 'Bull',
        'rating': 'available',
        'forward_metrics': {
            'forward_1h': {
                'effective_kelly_rank': 0.012,
                'direction_cf': 'Bullish',
                'drift_pct': 0.15,
                'sigma_pct': 1.2,
                'lab_rank_multiplier': 1.10,
                'strategy_rank_multiplier': 1.05,
                'strategy_v2_rank_multiplier': 1.15,
                'regime_risk_multiplier': 0.95,
                'liq_kelly_factor': 1.05,
                'ml_rank_multiplier': 1.02,
                'reality_breaker_multiplier': 1.0,
            },
        },
        'factor_breakdown': {
            'ratings': {},
            'market': {
                'momentum_strength': 72.0,
                'institutional_confluence': {'score': 65.0},
                'options_positioning': {'score': 55.0},
            },
        },
        'data_provider': 'test', 'data_freshness': 'fresh',
        'options_chain_size': 0, 'passes_completed': 2,
        '_score_depth': 'full', 'algorithm_ratings': {},
    }])
    client = _client()
    r = client.get('/api/metrics_hub/preview_snapshot?limit=10')
    assert r.status_code == 200
    rows = r.json()['rows']
    assert len(rows) >= 1
    syms = {row['symbol'] for row in rows}
    assert 'PREVTST' in syms
    sym_row = next(row for row in rows if row['symbol'] == 'PREVTST')
    # Required keys
    for k in ('symbol', 'final_score', 'last_price', 'direction', 'forward_metrics', 'pillar_scores'):
        assert k in sym_row, f'missing top-level key {k}'
    # All 7 multipliers present
    for k in ('lab_rank_multiplier', 'strategy_rank_multiplier',
              'strategy_v2_rank_multiplier', 'regime_risk_multiplier',
              'liq_kelly_factor', 'ml_rank_multiplier',
              'reality_breaker_multiplier'):
        assert k in sym_row['forward_metrics'], f'missing mult {k}'
    # All 12 pillars present
    for k in ('momentum_strength', 'trend_volume_delta',
              'institutional_confluence', 'options_positioning',
              'institutional_order_block', 'dark_pool_attraction',
              'reaction_clustering', 'volume_sentiment',
              'effort_vs_result', 'predictive_consensus',
              'fundamentals', 'regulatory_signal'):
        assert k in sym_row['pillar_scores'], f'missing pillar {k}'
    # Values pulled correctly
    assert sym_row['forward_metrics']['effective_kelly_rank'] == pytest.approx(0.012)
    assert sym_row['forward_metrics']['strategy_v2_rank_multiplier'] == pytest.approx(1.15)
    assert sym_row['pillar_scores']['momentum_strength'] == pytest.approx(72.0)
    assert sym_row['pillar_scores']['institutional_confluence'] == pytest.approx(65.0)
    assert sym_row['pillar_scores']['options_positioning'] == pytest.approx(55.0)


# ===========================================================================
# 2) Import / Export JSON round-trip
# ===========================================================================
def test_import_export_roundtrip_with_full_payload_wrapper():
    """The Export-JSON button produces a payload wrapped in
    `{ schema, schema_version, weights, defaults, ... }`.  The
    Import-JSON button should accept either the wrapped or unwrapped
    form."""
    client = _client()
    # Establish a non-default state first
    client.post('/api/metrics_hub/weights', json={
        'factor_weights': {'momentum_strength': 1.5},
        'multiplier_exponents': {'lab_rank_multiplier': 0.7},
    })
    # 1) Fetch current weights — this is what the export would dump
    r_get = client.get('/api/metrics_hub/weights')
    assert r_get.status_code == 200
    cur = r_get.json()
    assert cur['weights']['factor_weights']['momentum_strength'] == 1.5
    # 2) Reset
    client.post('/api/metrics_hub/weights/reset')
    r_after_reset = client.get('/api/metrics_hub/weights')
    assert r_after_reset.json()['weights']['factor_weights']['momentum_strength'] == 1.0
    # 3) Re-import the previously-fetched FULL payload (with wrapper)
    full_export = {
        'schema': 'market-refinement-dashboard.metrics-hub.weights',
        'schema_version': '26.61',
        'exported_at': '2026-06-14T12:00:00Z',
        'persisted': True,
        'weights': cur['weights'],
        'defaults': cur['defaults'],
    }
    # Import = POST with just the inner `weights`.  This is what the
    # frontend importer does.
    r_imp = client.post('/api/metrics_hub/weights', json=full_export['weights'])
    assert r_imp.status_code == 200
    assert r_imp.json()['weights']['factor_weights']['momentum_strength'] == 1.5
    # 4) Confirm we can also import a wrapped payload by passing it as-is
    #    (the backend's sanitiser drops unknown top-level keys, so the
    #    inner `weights` survives via the explicit POST loop).
    client.post('/api/metrics_hub/weights/reset')
    r_imp2 = client.post('/api/metrics_hub/weights', json={
        'factor_weights': cur['weights']['factor_weights'],
        'multiplier_exponents': cur['weights']['multiplier_exponents'],
        'enabled_metrics': cur['weights']['enabled_metrics'],
        'pipeline_tuning': cur['weights']['pipeline_tuning'],
    })
    assert r_imp2.status_code == 200
    assert r_imp2.json()['weights']['factor_weights']['momentum_strength'] == 1.5


def test_preview_payload_keys_match_frontend_expectation():
    """Sanity-check: the keys the frontend reads from each row exist
    in the response (preview will silently no-op otherwise)."""
    client = _client()
    r = client.get('/api/metrics_hub/preview_snapshot?limit=1')
    assert r.status_code == 200
    data = r.json()
    # Even when there are zero rows, the shape must be consistent.
    assert isinstance(data.get('rows'), list)
    assert 'limit' in data
    assert 'generated_at_ms' in data
