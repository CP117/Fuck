"""Phase 26.60 — End-to-end API integration tests.

Verifies that:
  * GET /api/registry/phase_2660 returns the full registry payload.
  * GET /api/future_mode/predictive_cache_metrics returns hit/miss stats.
  * GET /api/future_mode/cache_metrics now includes the
    `predictive_expansion` entry alongside the existing tiers.
"""
from __future__ import annotations

from fastapi.testclient import TestClient


def _client():
    from app.main import app
    return TestClient(app)


def test_registry_endpoint_returns_full_payload():
    client = _client()
    r = client.get('/api/registry/phase_2660')
    assert r.status_code == 200
    data = r.json()
    assert data['version'] == '26.60'
    assert len(data['standard_metrics']) == 10
    assert len(data['reality_breaker_overlays']) == 4
    assert len(data['composite_multipliers']) == 5
    keys = [m['key'] for m in data['standard_metrics']]
    assert 'msm_drift_premium' in keys
    assert 'ml_residual_edge' in keys
    # Sanity-check reality_breakers are flagged experimental
    for m in data['reality_breaker_overlays']:
        assert m['experimental'] is True


def test_predictive_cache_metrics_endpoint():
    client = _client()
    r = client.get('/api/future_mode/predictive_cache_metrics')
    assert r.status_code == 200
    data = r.json()
    assert 'predictive_expansion' in data
    stats = data['predictive_expansion']
    for k in ('size', 'hits', 'misses', 'hit_rate', 'miss_latency_ms_ema'):
        assert k in stats


def test_combined_cache_metrics_includes_predictive():
    client = _client()
    r = client.get('/api/future_mode/cache_metrics')
    assert r.status_code == 200
    data = r.json()
    # All four tiers represented
    for tier in ('advanced', 'lab', 'strategy', 'predictive_expansion'):
        assert tier in data, f'missing tier {tier} in cache_metrics'
    assert 'overall' in data
