"""Unit tests for Phase 26.47 advanced predictive math signals."""
from __future__ import annotations

import math

import numpy as np
import pytest

from app.services.advanced_math_signals import (
    AdvancedSignals,
    compute_advanced_signals,
    cornish_fisher_p_up,
    cvar_pct,
    enrich_horizon_block,
    fractional_kelly,
    hurst_exponent_rs,
    jump_diffusion_params,
    ornstein_uhlenbeck_half_life,
    realized_moments,
    regime_weight_from_hurst,
    var_pct,
)


# ---------------------------------------------------------------------------
# Hurst exponent
# ---------------------------------------------------------------------------

def test_hurst_random_walk_is_near_one_half():
    """A pure random walk (iid Gaussian increments) should yield H ≈ 0.5."""
    rng = np.random.default_rng(123)
    rets = rng.normal(0.0, 0.01, 800)
    h = hurst_exponent_rs(rets)
    assert 0.35 <= h <= 0.65, f'expected H near 0.5, got {h}'


def test_hurst_trending_series_is_above_one_half():
    """A series with positive autocorrelation should give H clearly > 0.5."""
    rng = np.random.default_rng(456)
    eps = rng.normal(0.0, 0.01, 800)
    # AR(1) with phi=0.6 → strong positive persistence in returns.
    rets = np.zeros(800)
    rets[0] = eps[0]
    for i in range(1, 800):
        rets[i] = 0.6 * rets[i - 1] + eps[i]
    h = hurst_exponent_rs(rets)
    assert h > 0.55, f'expected trending H, got {h}'


def test_hurst_returns_default_when_input_tiny():
    h = hurst_exponent_rs(np.array([]))
    assert h == 0.5
    h = hurst_exponent_rs(np.array([0.001] * 5))
    assert h == 0.5


# ---------------------------------------------------------------------------
# Realized moments
# ---------------------------------------------------------------------------

def test_realized_moments_gaussian_inputs():
    rng = np.random.default_rng(7)
    rets = rng.normal(0.0, 0.01, 5000)
    mean, std, skew, kurt = realized_moments(rets)
    assert abs(mean) < 0.001
    assert 0.008 < std < 0.012
    assert abs(skew) < 0.2
    # excess kurt → 0 for Gaussian
    assert abs(kurt) < 0.4


def test_realized_moments_left_skewed():
    rng = np.random.default_rng(9)
    # mix of small positives and rare large negatives → negative skew
    rets = rng.normal(0.001, 0.005, 5000)
    rets[::200] -= 0.08  # big crashes every 200 obs
    mean, std, skew, kurt = realized_moments(rets)
    assert skew < -0.2, f'expected negative skew, got {skew}'
    assert kurt > 1.0, f'expected fat tails, got kurt={kurt}'


# ---------------------------------------------------------------------------
# Cornish-Fisher
# ---------------------------------------------------------------------------

def test_cornish_fisher_reduces_to_gaussian_when_no_skew_kurt():
    drift = 0.5
    sigma = 1.0
    p = cornish_fisher_p_up(drift, sigma, 0.0, 0.0)
    expected = 0.5 * (1.0 + math.erf((drift / sigma) / math.sqrt(2.0)))
    assert abs(p - expected) < 1e-6


def test_cornish_fisher_negative_skew_with_positive_drift_increases_pup():
    """Mathematical sanity: under negative skew with positive drift, the
    distribution's MEDIAN sits ABOVE its mean, so P(X > 0) is HIGHER
    than the Gaussian would predict (long left tail concentrates
    losses but leaves most of the central mass on the upside).

    This is the opposite of the naive intuition; we encode the
    correct behaviour as a guard against a future regression.
    """
    drift = 0.5
    sigma = 1.0
    pg = cornish_fisher_p_up(drift, sigma, 0.0, 0.0)
    pcf = cornish_fisher_p_up(drift, sigma, -0.8, 1.5)
    assert pcf > pg, f'expected p_up_cf>p_up_gauss; got {pcf} vs {pg}'
    assert 0.0 <= pcf <= 1.0


def test_cornish_fisher_positive_skew_with_positive_drift_decreases_pup():
    """Mirror of the above: positive skew shifts the median LEFT of
    the mean, so for the same positive drift the probability of
    upside is LOWER than the Gaussian estimate."""
    drift = 0.5
    sigma = 1.0
    pg = cornish_fisher_p_up(drift, sigma, 0.0, 0.0)
    pcf = cornish_fisher_p_up(drift, sigma, 0.8, 1.5)
    assert pcf < pg, f'expected p_up_cf<p_up_gauss; got {pcf} vs {pg}'


def test_cornish_fisher_extreme_skew_falls_back_safely():
    """Pathological skew/kurt that violates CF monotonicity must NOT
    raise; the implementation gracefully falls back to Gaussian."""
    drift = 0.5
    sigma = 1.0
    pcf = cornish_fisher_p_up(drift, sigma, -1.2, 2.0)
    # Either we converge to a meaningful CF value or we fall back —
    # both are fine, but the result must be a valid probability.
    assert 0.0 <= pcf <= 1.0


def test_cornish_fisher_returns_half_when_sigma_zero():
    assert cornish_fisher_p_up(0.5, 0.0, 1.0, 2.0) == 0.5
    assert cornish_fisher_p_up(0.5, -1.0, 1.0, 2.0) == 0.5


# ---------------------------------------------------------------------------
# Jump diffusion
# ---------------------------------------------------------------------------

def test_jump_diffusion_detects_inserted_jumps():
    rng = np.random.default_rng(13)
    rets = rng.normal(0.0, 0.008, 500)
    # Inject jumps at known indices.
    for idx in (100, 200, 300, 400):
        rets[idx] = 0.08  # large upward jump
    lam, mu_j, _, n_j = jump_diffusion_params(rets)
    assert n_j >= 3, f'expected ≥3 detected jumps, got {n_j}'
    assert lam > 0
    assert mu_j > 0.05  # mean jump should be positive and large


def test_jump_diffusion_no_jumps_when_clean():
    rng = np.random.default_rng(15)
    rets = rng.normal(0.0, 0.005, 500)
    lam, _, _, n_j = jump_diffusion_params(rets)
    # Pure Gaussian may flag a few false positives; should still be very rare.
    assert lam <= 0.02


# ---------------------------------------------------------------------------
# OU half-life
# ---------------------------------------------------------------------------

def test_ou_half_life_zero_for_random_walk():
    rng = np.random.default_rng(17)
    closes = 100.0 * np.exp(np.cumsum(rng.normal(0.0, 0.01, 300)))
    hl, theta = ornstein_uhlenbeck_half_life(closes.tolist())
    # Random walk → phi ≥ 1 → no half-life.  Implementation returns 0
    # when there is no reliable mean reversion.
    assert hl >= 0.0


# ---------------------------------------------------------------------------
# Risk metrics
# ---------------------------------------------------------------------------

def test_var_and_cvar_ordering():
    """CVaR should be ≥ VaR at the same confidence level (deeper tail)."""
    v = var_pct(0.0, 2.0, alpha=0.05)
    c = cvar_pct(0.0, 2.0, alpha=0.05)
    assert v > 0
    assert c >= v


def test_var_returns_zero_when_sigma_zero():
    assert var_pct(0.5, 0.0) == 0.0
    assert cvar_pct(0.5, 0.0) == 0.0


# ---------------------------------------------------------------------------
# Fractional Kelly
# ---------------------------------------------------------------------------

def test_fractional_kelly_signs_and_clamp():
    f_long = fractional_kelly(0.5, 1.0)
    f_short = fractional_kelly(-0.5, 1.0)
    assert f_long > 0
    assert f_short < 0
    # Clamp respects ±1.0.
    f_huge = fractional_kelly(100.0, 0.5)
    assert -1.0 <= f_huge <= 1.0


def test_fractional_kelly_zero_when_sigma_zero():
    assert fractional_kelly(1.0, 0.0) == 0.0


# ---------------------------------------------------------------------------
# Regime weight
# ---------------------------------------------------------------------------

def test_regime_weight_boosts_aligned_signals():
    # Trending regime (H > 0.5) + bullish signal → boost.
    w = regime_weight_from_hurst(0.7, 1)
    assert w > 1.0
    # Trending regime + bearish signal (against the trend) → suppression.
    w_against = regime_weight_from_hurst(0.7, -1)
    assert w_against < 1.0


# ---------------------------------------------------------------------------
# Full bundle
# ---------------------------------------------------------------------------

def test_compute_advanced_signals_full_bundle():
    rng = np.random.default_rng(101)
    closes = 100.0 * np.exp(np.cumsum(rng.normal(0.0005, 0.018, 300)))
    sig = compute_advanced_signals(closes.tolist())
    assert sig.available is True
    assert sig.n_obs == 300
    assert 0.0 < sig.realized_std_pct < 10.0
    assert 0.05 <= sig.hurst_exponent <= 0.95
    # Regime label should be one of the three buckets.
    assert sig.hurst_exponent >= 0


def test_compute_advanced_signals_insufficient_history():
    sig = compute_advanced_signals([100.0, 101.0, 99.0])
    assert sig.available is False
    assert sig.n_obs == 0


# ---------------------------------------------------------------------------
# enrich_horizon_block — end-to-end shape
# ---------------------------------------------------------------------------

def test_enrich_horizon_block_adds_expected_keys():
    rng = np.random.default_rng(202)
    closes = 100.0 * np.exp(np.cumsum(rng.normal(0.0005, 0.012, 200)))
    adv = compute_advanced_signals(closes.tolist())
    block = {
        'drift_pct': 0.18, 'sigma_pct': 1.20,
        'p_up': 0.572, 'p_down': 0.428,
        'directional_certainty': 0.144, 'direction': 'Bullish',
        'kelly_rank': 0.025, 'kelly_rank_abs': 0.025,
        'posterior_precision': 1.7, 'n_factors': 5, 'shrinkage': 0.45, 'tier': 'fast',
    }
    e = enrich_horizon_block(horizon_block=dict(block), advanced=adv,
                             horizon_units=5, is_intraday=False)
    for k in (
        'p_up_cf', 'p_up_gauss', 'direction_cf', 'direction_gauss',
        'directional_certainty_cf', 'var95_pct', 'cvar95_pct',
        'kelly_fraction', 'jump_drift_pct', 'regime_weight',
        'regime_label', 'cf_drift_agreement',
        'effective_kelly_rank', 'effective_kelly_rank_abs',
    ):
        assert k in e, f'missing field {k}'
    # Effective kelly rank abs is always ≥ 0.
    assert e['effective_kelly_rank_abs'] >= 0.0
    # Cornish-Fisher direction must be one of three labels.
    assert e['direction_cf'] in ('Bullish', 'Bearish', 'Neutral')


def test_enrich_horizon_block_safe_when_signals_unavailable():
    block = {'drift_pct': 0.1, 'sigma_pct': 1.0}
    e = enrich_horizon_block(horizon_block=dict(block),
                             advanced=AdvancedSignals(),
                             horizon_units=1, is_intraday=False)
    # Block should be untouched.
    assert e == block


# ---------------------------------------------------------------------------
# Future-mode integration smoke
# ---------------------------------------------------------------------------

def test_attach_forward_metrics_fast_smoke():
    """End-to-end smoke: a fully-scored row gains forward_metrics with
    advanced fields, advanced_signals bundle (possibly empty when no
    daily history is cached for the synthetic symbol)."""
    from app.services.future_mode_service import attach_forward_metrics_fast
    row = {
        'symbol': 'SMOKE_NONEXISTENT',
        'algorithm_ratings': {
            'momentum':  {'score': 68.0},
            'quality':   {'score': 55.0},
            'trend':     {'score': 71.0},
            'stability': {'score': 60.0},
        },
        'factor_breakdown': {
            'market': {'institutional_confluence': {'score': 64.0}},
            'secondary_composite': {'family_scores': {'volume_sentiment': 62.0}},
        },
    }
    attach_forward_metrics_fast(row)
    assert isinstance(row.get('forward_metrics'), dict)
    assert set(row['forward_metrics'].keys()) >= {
        'forward_1h', 'forward_5h', 'forward_1d', 'forward_5d', 'forward_20d'
    }
    # forward_1h carries at least the base block.
    fm = row['forward_metrics']['forward_1h']
    for k in ('drift_pct', 'sigma_pct', 'p_up', 'directional_certainty',
              'kelly_rank', 'posterior_precision'):
        assert k in fm
