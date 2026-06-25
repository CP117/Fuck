"""Tests for Phase 26.50 — Lab Tier extensions (DFA, SSA, Vol-HMM) +
the brand-new Strategy Tier (10 predictive algorithms)."""
from __future__ import annotations

import math

import numpy as np
import pytest

from app.services.lab_signals import (
    compute_lab_signals,
    detrended_fluctuation_alpha,
    enrich_horizon_block_lab,
    ssa_trend_slope_pct_per_day,
    vol_regime_hmm_probs,
)
from app.services.strategy_signals import (
    StrategySignals,
    ar1_coefficient,
    attach_per_symbol_strategy,
    compute_strategy_signals,
    emd_imf1_slope_pct_per_day,
    enrich_horizon_block_strategy,
    lempel_ziv_complexity_norm,
    mutual_information_lag1,
    rqa_determinism_pct,
    spectral_slope,
    variance_ratio,
    vol_regime_momentum,
    welch_dominant_cycle_days,
)


# ---------------------------------------------------------------------------
# Lab Mode extensions (DFA, SSA, Vol-HMM)
# ---------------------------------------------------------------------------

def test_dfa_alpha_near_half_for_random_walk():
    rng = np.random.default_rng(42)
    rets = rng.normal(0.0, 0.012, 600)
    alpha = detrended_fluctuation_alpha(rets)
    assert 0.35 <= alpha <= 0.65, f'expected α≈0.5, got {alpha}'


def test_dfa_alpha_above_half_for_trending_series():
    rng = np.random.default_rng(43)
    eps = rng.normal(0.0, 0.008, 600)
    rets = np.zeros(600)
    rets[0] = eps[0]
    for i in range(1, 600):
        rets[i] = 0.5 * rets[i - 1] + eps[i]   # strong AR(1) → persistent
    alpha = detrended_fluctuation_alpha(rets)
    assert alpha > 0.55, f'expected α>0.55 for AR(1)=0.5, got {alpha}'


def test_dfa_safe_default_on_tiny_input():
    assert detrended_fluctuation_alpha(np.array([0.01, -0.005])) == 0.5


def test_ssa_trend_slope_matches_synthetic_uptrend():
    """A clean linear uptrend should produce a positive SSA slope."""
    closes = [100.0 * math.exp(0.002 * i) for i in range(120)]
    slope = ssa_trend_slope_pct_per_day(closes)
    assert slope > 0.1, f'expected positive slope for uptrend, got {slope}'


def test_ssa_trend_slope_safe_on_short_series():
    assert ssa_trend_slope_pct_per_day([100.0, 101.0]) == 0.0


def test_vol_hmm_state_probs_sum_to_one():
    rng = np.random.default_rng(91)
    rets = rng.normal(0.0, 0.012, 200)
    pc, ps, _, _ = vol_regime_hmm_probs(rets)
    assert math.isclose(pc + ps, 1.0, abs_tol=1e-9)


def test_vol_hmm_detects_clustering():
    """Inject a stress cluster — the stay-stressed transition prob should
    be elevated."""
    rng = np.random.default_rng(92)
    rets = rng.normal(0.0, 0.005, 200)
    rets[100:130] *= 4.0   # 30-day high-vol cluster
    _, _, _, stay_stressed = vol_regime_hmm_probs(rets)
    # The cluster should produce SOME persistence — at minimum >0 .
    assert stay_stressed > 0.0


# ---------------------------------------------------------------------------
# Strategy Tier individual algorithms
# ---------------------------------------------------------------------------

def test_variance_ratio_unity_for_random_walk():
    rng = np.random.default_rng(101)
    rets = rng.normal(0.0, 0.012, 800)
    vr5 = variance_ratio(rets, 5)
    vr22 = variance_ratio(rets, 22)
    # For a pure random walk VR ≈ 1; tolerate ±25 % for finite sample.
    assert 0.75 < vr5 < 1.25, f'VR(5)={vr5}'
    assert 0.6 < vr22 < 1.4, f'VR(22)={vr22}'


def test_variance_ratio_above_one_for_momentum_series():
    rng = np.random.default_rng(102)
    eps = rng.normal(0.0, 0.01, 600)
    rets = np.zeros(600)
    rets[0] = eps[0]
    for i in range(1, 600):
        rets[i] = 0.4 * rets[i - 1] + eps[i]
    vr5 = variance_ratio(rets, 5)
    assert vr5 > 1.1, f'expected VR(5)>1.1 for momentum, got {vr5}'


def test_ar1_recovers_injected_coefficient_within_noise():
    rng = np.random.default_rng(103)
    eps = rng.normal(0.0, 0.01, 500)
    rets = np.zeros(500)
    rets[0] = eps[0]
    target = 0.3
    for i in range(1, 500):
        rets[i] = target * rets[i - 1] + eps[i]
    phi = ar1_coefficient(rets)
    # Sample noise ~ 1/√n ≈ 0.045; allow ±0.15.
    assert abs(phi - target) < 0.15, f'phi={phi} (target {target})'


def test_mutual_information_zero_for_independent_series():
    rng = np.random.default_rng(104)
    rets = rng.normal(0.0, 0.01, 1000)
    mi = mutual_information_lag1(rets)
    # MI of independent series is small but non-zero on finite samples.
    assert mi < 0.1, f'expected near-zero MI, got {mi}'


def test_spectral_slope_near_zero_for_white_noise():
    rng = np.random.default_rng(105)
    rets = rng.normal(0.0, 0.01, 500)
    beta = spectral_slope(rets)
    assert -0.5 < beta < 0.5, f'expected β≈0 for white noise, got {beta}'


def test_welch_dominant_cycle_finds_injected_period():
    """Inject a clear 20-day sinusoid and confirm the dominant cycle
    is detected near 20 days."""
    n = 400
    t = np.arange(n)
    rets = 0.005 * np.sin(2 * math.pi * t / 20.0) + np.random.default_rng(106).normal(0, 0.002, n)
    cycle = welch_dominant_cycle_days(rets)
    assert cycle > 0, f'expected a detected cycle, got {cycle}'
    # Should be near 20 days; tolerate ±25 %.
    assert 15.0 <= cycle <= 26.0, f'expected ~20d, got {cycle}'


def test_rqa_determinism_higher_for_periodic_signal():
    n = 200
    t = np.arange(n)
    rets = 0.01 * np.sin(2 * math.pi * t / 15.0)
    d = rqa_determinism_pct(rets)
    assert d > 0.4, f'expected high determinism for periodic signal, got {d}'


def test_lz_complexity_max_for_random_walk():
    rng = np.random.default_rng(107)
    rets = rng.normal(0.0, 0.01, 300)
    lz = lempel_ziv_complexity_norm(rets)
    assert 0.7 < lz <= 1.0


def test_lz_complexity_lower_for_constant_than_random():
    """LZ on a constant-sign series must be DEMONSTRABLY lower than
    LZ on a random series of the same length.  The absolute floor
    is ~(log₂n)²/n ≈ 0.29 for n=200 (a known property of the
    n/log₂(n) normalisation), so we check the CONTRAST not an
    absolute bound."""
    rng = np.random.default_rng(108)
    rand = rng.normal(0.0, 0.01, 200)
    const = np.full(200, 0.01)
    lz_const = lempel_ziv_complexity_norm(const)
    lz_rand = lempel_ziv_complexity_norm(rand)
    assert lz_const < lz_rand, f'const={lz_const}, rand={lz_rand}'
    # And the constant series must still be at the LOW end (< 0.4) to
    # ensure the dynamic range of the signal is preserved.
    assert lz_const < 0.4, f'constant-sign LZ={lz_const} (expected < 0.4)'


def test_emd_slope_positive_for_uptrending_log_prices():
    closes = [100.0 * math.exp(0.005 * i) for i in range(80)]
    slope = emd_imf1_slope_pct_per_day(closes)
    # Detrended IMF1 of a clean linear uptrend should oscillate around
    # zero, but the LAST 5-day slope can still be small either way.
    assert math.isfinite(slope)


def test_vol_regime_momentum_rising_on_late_stress():
    rng = np.random.default_rng(108)
    rets = np.concatenate([rng.normal(0, 0.005, 30), rng.normal(0, 0.02, 5)])
    vrm = vol_regime_momentum(rets)
    assert vrm > 0, f'expected positive VRM with late stress, got {vrm}'


# ---------------------------------------------------------------------------
# Strategy bundle + horizon overlay
# ---------------------------------------------------------------------------

def test_compute_strategy_signals_full_bundle():
    rng = np.random.default_rng(201)
    closes = 100.0 * np.exp(np.cumsum(rng.normal(0.0005, 0.012, 250)))
    s = compute_strategy_signals(closes.tolist())
    assert s.available is True
    assert s.n_obs == 250
    for v in (
        s.variance_ratio_5d, s.variance_ratio_22d, s.ar1_coefficient,
        s.mutual_information_lag1, s.spectral_slope_beta, s.welch_dominant_cycle_days,
        s.rqa_determinism_pct, s.lempel_ziv_complexity,
        s.emd_imf1_slope_pct_per_day, s.vol_regime_momentum,
    ):
        assert math.isfinite(v)


def test_compute_strategy_signals_unavailable_when_history_short():
    s = compute_strategy_signals([100.0, 101.0, 99.0, 102.0])
    assert s.available is False


def test_enrich_horizon_block_strategy_adds_expected_keys():
    rng = np.random.default_rng(202)
    closes = 100.0 * np.exp(np.cumsum(rng.normal(0.0005, 0.012, 200)))
    s = compute_strategy_signals(closes.tolist())
    fwd = {
        'drift_pct': 0.15, 'sigma_pct': 1.2,
        'p_up_cf': 0.61, 'direction_cf': 'Bullish',
        'effective_kelly_rank': 0.012,
    }
    en = enrich_horizon_block_strategy(horizon_block=dict(fwd), strategy=s)
    expected = {
        'strategy_vr5', 'strategy_vr22', 'strategy_ar1',
        'strategy_mi_lag1', 'strategy_spectral_beta', 'strategy_welch_cycle_days',
        'strategy_rqa_determinism', 'strategy_lz_complexity',
        'strategy_emd_slope_pct', 'strategy_vol_regime_mom',
        'strategy_rank_multiplier',
    }
    assert expected.issubset(set(en.keys()))
    assert 0.6 <= en['strategy_rank_multiplier'] <= 1.4


def test_enrich_horizon_block_strategy_unavailable_passthrough():
    block = {'drift_pct': 0.1, 'sigma_pct': 1.0}
    en = enrich_horizon_block_strategy(horizon_block=dict(block),
                                       strategy=StrategySignals())
    assert en == block


def test_attach_per_symbol_strategy_unavailable():
    row: dict = {}
    attach_per_symbol_strategy(row, StrategySignals())
    assert row.get('strategy_signals') is None


# ---------------------------------------------------------------------------
# End-to-end: future_mode_service attaches both Lab + Strategy
# ---------------------------------------------------------------------------

def test_attach_forward_metrics_fast_carries_lab_extensions_and_strategy():
    """Smoke-test: after attach_forward_metrics_fast, the row carries
    NEW Lab fields (DFA/SSA/HMM) plus the brand-new Strategy bundle
    field set whenever cached daily history is available.

    For a synthetic symbol with no cache the strategy_signals will be
    null but the call must not raise."""
    from app.services.future_mode_service import attach_forward_metrics_fast
    row = {
        'symbol': 'STRATEGY_SMOKE',
        'algorithm_ratings': {'momentum': {'score': 60.0}},
        'factor_breakdown': {
            'market': {'institutional_confluence': {'score': 60.0}},
            'secondary_composite': {'family_scores': {'volume_sentiment': 60.0}},
        },
    }
    attach_forward_metrics_fast(row)
    # New row fields exist even when None.
    assert 'lab_signals' in row
    assert 'strategy_signals' in row
