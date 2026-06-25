"""Phase 26.61 — Metrics Hub backend tests.

Covers:
  * Default weight matrix shape + clamps
  * Sanitisation: out-of-range / non-finite / unknown keys
  * Load / save / reset round-trip
  * Hot-path helpers: apply_multiplier_exponent, factor_weight, metric_enabled
  * GET/POST /api/metrics_hub/* endpoints
  * Exponent thread-through into LAB / STRATEGY / PREDICTIVE multipliers
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def _reset_user_weights_between_tests(tmp_path, monkeypatch):
    """Point _WEIGHTS_PATH at a per-test temp file so the suite never
    pollutes the real `app/data/metrics_hub_weights.json`."""
    from app.services import metrics_hub_service as svc
    weights_file = tmp_path / 'metrics_hub_weights.json'
    monkeypatch.setattr(svc, '_WEIGHTS_PATH', weights_file)
    yield


def _client():
    from app.main import app
    return TestClient(app)


# ===========================================================================
# 1) Default matrix
# ===========================================================================
def test_default_weights_structure():
    from app.services.metrics_hub_service import get_default_weights
    d = get_default_weights()
    assert set(d.keys()) == {'factor_weights', 'multiplier_exponents',
                              'enabled_metrics', 'pipeline_tuning'}
    # Every factor weight defaults to 1.0
    for v in d['factor_weights'].values():
        assert v == 1.0
    # Every multiplier exponent defaults to 1.0
    for v in d['multiplier_exponents'].values():
        assert v == 1.0
    # Reality-breaker metrics default DISABLED in enable mask
    assert d['enabled_metrics']['local_causal_cone_signal'] is False
    assert d['enabled_metrics']['quantum_path_interference_index'] is False
    assert d['enabled_metrics']['local_lyapunov_volatility_exponent'] is False
    assert d['enabled_metrics']['temporal_renormalization_score'] is False
    # Standard metrics default ENABLED
    assert d['enabled_metrics']['msm_drift_premium'] is True


# ===========================================================================
# 2) Sanitisation
# ===========================================================================
def test_sanitise_clamps_out_of_range_values():
    from app.services.metrics_hub_service import save_weights, load_weights
    save_weights({
        'factor_weights': {
            'momentum_strength': 99.0,    # out of range — clamp to 2.0
            'fundamentals': -5.0,         # out of range — clamp to 0.0
        },
        'multiplier_exponents': {
            'lab_rank_multiplier': 50.0,  # clamp to 2.0
        },
        'enabled_metrics': {
            'msm_drift_premium': 'no',    # coerce False
            'ts_nonlinear_dependence': 1, # coerce True
        },
    })
    w = load_weights()
    assert w['factor_weights']['momentum_strength'] == 2.0
    assert w['factor_weights']['fundamentals'] == 0.0
    assert w['multiplier_exponents']['lab_rank_multiplier'] == 2.0
    assert w['enabled_metrics']['msm_drift_premium'] is False
    assert w['enabled_metrics']['ts_nonlinear_dependence'] is True


def test_sanitise_drops_unknown_keys():
    from app.services.metrics_hub_service import save_weights, load_weights
    save_weights({
        'factor_weights': {
            'momentum_strength': 1.5,
            'made_up_pillar': 99.0,   # unknown — drop silently
        },
    })
    w = load_weights()
    assert w['factor_weights']['momentum_strength'] == 1.5
    assert 'made_up_pillar' not in w['factor_weights']


def test_sanitise_handles_non_finite_values():
    from app.services.metrics_hub_service import save_weights, load_weights
    save_weights({
        'factor_weights': {
            'momentum_strength': float('nan'),
            'fundamentals': float('inf'),
        },
        'multiplier_exponents': {
            'lab_rank_multiplier': float('-inf'),
        },
    })
    w = load_weights()
    # Non-finite values fall back to the DEFAULT (1.0)
    assert w['factor_weights']['momentum_strength'] == 1.0
    assert w['factor_weights']['fundamentals'] == 1.0
    assert w['multiplier_exponents']['lab_rank_multiplier'] == 1.0


def test_missing_file_yields_defaults():
    from app.services.metrics_hub_service import load_weights, get_default_weights
    # _WEIGHTS_PATH is in tmp_path and starts non-existent
    assert load_weights() == get_default_weights()


def test_save_then_load_roundtrips():
    from app.services.metrics_hub_service import save_weights, load_weights
    sent = {
        'factor_weights': {'momentum_strength': 1.5},
        'multiplier_exponents': {'strategy_rank_multiplier': 0.5},
    }
    saved = save_weights(sent)
    loaded = load_weights()
    assert saved == loaded
    assert loaded['factor_weights']['momentum_strength'] == 1.5
    assert loaded['multiplier_exponents']['strategy_rank_multiplier'] == 0.5


def test_reset_wipes_persisted_overrides():
    from app.services.metrics_hub_service import save_weights, reset_weights, get_default_weights
    save_weights({'factor_weights': {'momentum_strength': 0.5}})
    reset = reset_weights()
    assert reset == get_default_weights()


# ===========================================================================
# 3) Hot-path helpers
# ===========================================================================
def test_apply_multiplier_exponent_identity_with_default_weights():
    from app.services.metrics_hub_service import apply_multiplier_exponent
    # Default exponent is 1.0 → multiplier unchanged
    assert apply_multiplier_exponent('lab_rank_multiplier', 1.20) == pytest.approx(1.20)
    assert apply_multiplier_exponent('strategy_rank_multiplier', 0.85) == pytest.approx(0.85)


def test_apply_multiplier_exponent_zero_neutralises():
    from app.services.metrics_hub_service import apply_multiplier_exponent, save_weights
    save_weights({'multiplier_exponents': {'lab_rank_multiplier': 0.0}})
    # multiplier ^ 0 = 1, regardless of multiplier value
    assert apply_multiplier_exponent('lab_rank_multiplier', 0.65) == pytest.approx(1.0)
    assert apply_multiplier_exponent('lab_rank_multiplier', 1.35) == pytest.approx(1.0)


def test_apply_multiplier_exponent_amplifies():
    from app.services.metrics_hub_service import apply_multiplier_exponent, save_weights
    save_weights({'multiplier_exponents': {'strategy_rank_multiplier': 2.0}})
    # 1.2 ** 2 = 1.44
    assert apply_multiplier_exponent('strategy_rank_multiplier', 1.2) == pytest.approx(1.44)


def test_apply_multiplier_exponent_clamped_to_pipeline_tuning():
    from app.services.metrics_hub_service import apply_multiplier_exponent, save_weights
    save_weights({
        'multiplier_exponents': {'strategy_rank_multiplier': 2.0},
        'pipeline_tuning': {'multiplier_ceiling': 1.5},
    })
    # 1.5 ** 2 = 2.25 → clamped to ceiling 1.5
    assert apply_multiplier_exponent('strategy_rank_multiplier', 1.5) == pytest.approx(1.5)


def test_metric_enabled_default_state():
    from app.services.metrics_hub_service import metric_enabled
    assert metric_enabled('msm_drift_premium') is True
    assert metric_enabled('local_causal_cone_signal') is False
    # Unknown metric — defaults to enabled
    assert metric_enabled('some_future_metric') is True


# ===========================================================================
# 4) API endpoints
# ===========================================================================
def test_get_metrics_hub_status_basic_shape():
    client = _client()
    r = client.get('/api/metrics_hub/status')
    assert r.status_code == 200
    data = r.json()
    for key in ('algorithms', 'providers', 'caches', 'priority_lane',
                'phase_2660_registry', 'weights', 'defaults'):
        assert key in data, f'missing section {key}'
    assert isinstance(data['algorithms'], list) and len(data['algorithms']) >= 5
    assert isinstance(data['providers'], list) and len(data['providers']) >= 3


def test_get_weights_endpoint_matches_defaults_initially():
    from app.services.metrics_hub_service import get_default_weights
    client = _client()
    r = client.get('/api/metrics_hub/weights')
    assert r.status_code == 200
    data = r.json()
    assert data['weights'] == get_default_weights()
    assert data['defaults'] == get_default_weights()


def test_post_weights_clamps_and_persists():
    client = _client()
    payload = {
        'factor_weights': {'momentum_strength': 1.7, 'fundamentals': 99.0},
        'multiplier_exponents': {'lab_rank_multiplier': 0.5},
        'enabled_metrics': {'msm_drift_premium': False},
    }
    r = client.post('/api/metrics_hub/weights', json=payload)
    assert r.status_code == 200
    saved = r.json()['weights']
    # The 99.0 was clamped down to 2.0
    assert saved['factor_weights']['momentum_strength'] == 1.7
    assert saved['factor_weights']['fundamentals'] == 2.0
    assert saved['multiplier_exponents']['lab_rank_multiplier'] == 0.5
    assert saved['enabled_metrics']['msm_drift_premium'] is False
    # Confirm it's persistent
    r2 = client.get('/api/metrics_hub/weights')
    assert r2.json()['weights'] == saved


def test_post_weights_reset():
    client = _client()
    client.post('/api/metrics_hub/weights', json={
        'factor_weights': {'momentum_strength': 0.2}})
    r = client.post('/api/metrics_hub/weights/reset')
    assert r.status_code == 200
    data = r.json()
    assert data['weights']['factor_weights']['momentum_strength'] == 1.0


# ===========================================================================
# 5) Exponent thread-through into the SCORING pipelines
# ===========================================================================
def test_predictive_enrichment_honours_user_exponent():
    """Setting reality_breaker_multiplier exponent to 0 must neutralise
    the RB multiplier in the enriched horizon block (when reality
    breakers are computed)."""
    from app.services.metrics_hub_service import save_weights
    from app.services.predictive_expansion import (
        compute_predictive_expansion, enrich_horizon_block_predictive,
    )
    import numpy as np
    rng = np.random.RandomState(7)
    closes = (100 * np.exp(np.cumsum(rng.normal(0.001, 0.012, 220)))).tolist()
    driver = rng.normal(0.0005, 0.010, 220).tolist()
    sigs = compute_predictive_expansion(
        closes, driver_returns=driver,
        per_horizon_drift_to_vol={'1h_hold': 0.05, '5h_hold': 0.08,
                                   '1d_hold': 0.10, '5d_hold': 0.12,
                                   '20d_hold': 0.15},
        include_reality_breakers=True,
    )
    # Default: exponent = 1 → multiplier is unaltered
    block_default = {}
    enrich_horizon_block_predictive(horizon_block=block_default, signals=sigs,
                                     include_reality_breakers=True)
    default_rb = block_default['reality_breaker_multiplier']
    # User override: exponent = 0 → multiplier neutralised to 1.0
    save_weights({'multiplier_exponents': {'reality_breaker_multiplier': 0.0}})
    block_zero = {}
    enrich_horizon_block_predictive(horizon_block=block_zero, signals=sigs,
                                     include_reality_breakers=True)
    assert block_zero['reality_breaker_multiplier'] == pytest.approx(1.0)
    # Sanity: the two are different unless the original was already 1.0
    if default_rb != 1.0:
        assert block_zero['reality_breaker_multiplier'] != default_rb


def test_predictive_enrichment_masking_neutralises_multiplier():
    """Masking the metrics that feed ml_rank_multiplier should
    neutralise the multiplier in the output block."""
    from app.services.metrics_hub_service import save_weights
    from app.services.predictive_expansion import (
        compute_predictive_expansion, enrich_horizon_block_predictive,
    )
    import numpy as np
    rng = np.random.RandomState(11)
    closes = (100 * np.exp(np.cumsum(rng.normal(0.001, 0.012, 220)))).tolist()
    sigs = compute_predictive_expansion(closes)
    save_weights({'enabled_metrics': {'ml_residual_edge': False}})
    block = {}
    enrich_horizon_block_predictive(horizon_block=block, signals=sigs)
    assert block['ml_rank_multiplier'] == pytest.approx(1.0)


def test_strategy_multiplier_honours_user_exponent():
    """Setting strategy_rank_multiplier exponent to 0 should neutralise
    the multiplier the Strategy Tier writes onto each horizon block."""
    import numpy as np
    from app.services.metrics_hub_service import save_weights
    from app.services.strategy_signals import (
        compute_strategy_signals, enrich_horizon_block_strategy,
    )
    rng = np.random.RandomState(2)
    closes = (100 * np.exp(np.cumsum(rng.normal(0.001, 0.012, 220)))).tolist()
    sigs = compute_strategy_signals(closes)
    save_weights({'multiplier_exponents': {'strategy_rank_multiplier': 0.0}})
    block = {}
    enrich_horizon_block_strategy(horizon_block=block, strategy=sigs)
    assert block['strategy_rank_multiplier'] == pytest.approx(1.0)
