"""Phase 26.60 — Predictive Expansion Pack.

This module is the THIRD experimental signal suite (after Lab Mode
and Strategy Tier).  It implements the 10 standard metrics + 4
"reality-breaker" advanced overlays from the integration spec:

Standard (always computed; per-toggle blended into ranking)
-----------------------------------------------------------
1.  msm_drift_premium            — expected drift of the current
                                   hidden Markov regime vs the long-run mean.
2.  ts_nonlinear_dependence      — forecast lift of a nonlinear model
                                   over a linear AR baseline (0..1).
3.  trend_curvature_pct          — local SSA-trend quadratic
                                   coefficient (% per period^2).
4.  lead_lag_influence           — predictive lift over an AR-only
                                   baseline when index/sector drivers
                                   are included (0..1).
5.  volofvol_regime_score        — probability the volatility process
                                   itself is in a high-vol-of-vol regime.
6.  multiscale_consistency       — directional agreement across
                                   1h, 5h, 1d, 5d, 20d horizons (-1..1).
7.  entropy_regime_stability     — 1 - normalised entropy of the
                                   rolling regime label sequence (0..1).
8.  drawdown_memory_score        — mean forward-return difference
                                   after deep drawdowns vs calm days.
9.  liq_adjusted_signal          — predictability score × liquidity
                                   score, both normalised to [0, 1].
10. ml_residual_edge             — z-scored residual of a tiny ridge-
                                   regression baseline vs a saturating
                                   nonlinear blend.

Reality-breaker overlays (opt-in, behind Advanced Experimental Mode)
--------------------------------------------------------------------
11. local_causal_cone_signal             (LCC)  — coherent upstream
                                                  driver field, σ-scaled.
12. quantum_path_interference_index      (QPII) — complex-amplitude
                                                  Monte-Carlo path
                                                  interference vs classical
                                                  expectation.
13. local_lyapunov_volatility_exponent   (LLVE) — local nonlinear
                                                  trajectory divergence.
14. temporal_renormalization_score       (TRS)  — sign-flipped slope of
                                                  drift-to-vol vs log
                                                  horizon (small magnitude
                                                  = stable scale flow).

Composite multipliers
---------------------
* strategy_v2_rank_multiplier   ∈ [0.6, 1.4]
* regime_risk_multiplier        ∈ [0.6, 1.4]
* ml_rank_multiplier            ∈ [0.8, 1.2]
* liq_kelly_factor              ∈ [0.7, 1.3]
* reality_breaker_multiplier    ∈ [0.5, 1.5]  (DEFAULT OFF)

All formulas follow the PDF spec.  Where the spec demands inputs we
don't natively have (full cross-asset graph, transfer-entropy
network, ETF basket beta), we use **soft, transparent proxies
derived from cached data**:
  * Driver basket   → demeaned cumulative return as a market proxy.
  * Influence graph → AR(1) cross-correlations across the bucket
                      top-N symbols (filled in by the caller).
  * Markov regimes  → 2-state HMM on returns (already in Lab signals
                      indirectly; we recompute lean for this module).
The functions degrade to NEUTRAL outputs when data is missing — they
NEVER raise.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Sequence

import numpy as np


_MIN_HISTORY = 40
_EPS = 1e-9


# =========================================================================
# Dataclass — per-symbol Phase 26.60 bundle
# =========================================================================
@dataclass
class PredictiveExpansionSignals:
    """Per-symbol Phase 26.60 bundle.  Safe defaults when history is
    insufficient — caller checks `available`."""
    available: bool = False
    n_obs: int = 0
    # Phase 26.61d — sentinel marking whether the 4 reality_breaker
    # overlays were actually computed (vs. left at default 0.0).  The
    # cache uses this to decide whether to recompute when a caller
    # asks for reality_breakers but the cached bundle didn't compute
    # them.
    reality_breakers_computed: bool = False

    # 10 standard metrics (in spec order)
    msm_drift_premium: float = 0.0
    ts_nonlinear_dependence: float = 0.0
    trend_curvature_pct: float = 0.0
    lead_lag_influence: float = 0.0
    volofvol_regime_score: float = 0.0
    multiscale_consistency: float = 0.0
    entropy_regime_stability: float = 0.0
    drawdown_memory_score: float = 0.0
    liq_adjusted_signal: float = 0.0
    ml_residual_edge: float = 0.0

    # 4 reality-breaker overlays (DEFAULT NEUTRAL — computed only
    # when the caller wants them; the dataclass carries values so the
    # snapshot row can show them even when the blend is OFF).
    local_causal_cone_signal: float = 0.0
    quantum_path_interference_index: float = 0.0
    local_lyapunov_volatility_exponent: float = 0.0
    temporal_renormalization_score: float = 0.0

    # Auxiliary diagnostics
    liquidity_score_norm: float = 0.5
    predictability_score_norm: float = 0.5
    notes: list = field(default_factory=list)


# =========================================================================
# Numerical helpers — all degrade to neutral on bad input
# =========================================================================
def _safe_returns(closes: Sequence[float]) -> np.ndarray:
    closes = np.asarray(closes, dtype=float)
    closes = closes[np.isfinite(closes) & (closes > 0)]
    if closes.size < 2:
        return np.empty(0, dtype=float)
    return np.diff(np.log(closes))


def _clamp(x: float, lo: float, hi: float) -> float:
    if not np.isfinite(x):
        return (lo + hi) / 2.0
    return max(lo, min(hi, float(x)))


# =========================================================================
# (1) msm_drift_premium  —  2-state HMM on returns; weighted regime drift
# =========================================================================
def _msm_drift_premium(returns: np.ndarray) -> float:
    """Lightweight 2-state Markov-switching mean approximation.

    Fits an EM-style 2-Gaussian mixture on returns (no transition
    matrix) and reports:
        sum_k p_T,k * mu_k  -  mean(returns)
    The simplification is intentional: we don't need exact filtered
    state probabilities for ranking — only a stable per-symbol signed
    "current regime drift premium" that the spec defines.  Returns a
    %-shaped daily-drift premium (i.e. multiplied by 100 in caller).
    """
    if returns.size < 30:
        return 0.0
    r = returns
    mu_global = float(np.mean(r))
    # Initialise: split by median
    med = float(np.median(r))
    a = r[r <= med]
    b = r[r >  med]
    if a.size < 5 or b.size < 5:
        return 0.0
    mu_a, mu_b = float(np.mean(a)), float(np.mean(b))
    sd_a = float(np.std(a)) + _EPS
    sd_b = float(np.std(b)) + _EPS
    pi_a, pi_b = a.size / r.size, b.size / r.size
    # Two EM iterations are enough for this purpose (we don't need
    # convergence — just a softly-weighted regime split).
    for _ in range(2):
        # E-step (Gaussian responsibilities)
        ra = pi_a * np.exp(-0.5 * ((r - mu_a) / sd_a) ** 2) / (sd_a + _EPS)
        rb = pi_b * np.exp(-0.5 * ((r - mu_b) / sd_b) ** 2) / (sd_b + _EPS)
        total = ra + rb + _EPS
        wa = ra / total
        wb = rb / total
        # M-step
        wsum_a = wa.sum() + _EPS
        wsum_b = wb.sum() + _EPS
        mu_a = float((wa * r).sum() / wsum_a)
        mu_b = float((wb * r).sum() / wsum_b)
        sd_a = float(math.sqrt(((wa * (r - mu_a) ** 2).sum() / wsum_a))) + _EPS
        sd_b = float(math.sqrt(((wb * (r - mu_b) ** 2).sum() / wsum_b))) + _EPS
        pi_a = float(wsum_a / r.size)
        pi_b = float(wsum_b / r.size)
    # Current regime probabilities — use the LAST observation's
    # responsibilities to pin "current" drift.
    last = float(r[-1])
    la = pi_a * math.exp(-0.5 * ((last - mu_a) / sd_a) ** 2) / (sd_a + _EPS)
    lb = pi_b * math.exp(-0.5 * ((last - mu_b) / sd_b) ** 2) / (sd_b + _EPS)
    total = la + lb + _EPS
    p_now_a, p_now_b = la / total, lb / total
    premium = (p_now_a * mu_a + p_now_b * mu_b) - mu_global
    # Return as PCT (the spec leaves units to the caller; we use %)
    return _clamp(premium * 100.0, -5.0, 5.0)


# =========================================================================
# (2) ts_nonlinear_dependence  —  AR(p) vs threshold-AR R² lift
# =========================================================================
def _ts_nonlinear_dependence(returns: np.ndarray) -> float:
    """Compare a linear AR(2) fit against a *threshold*-AR(2) fit
    (different slopes when r_{t-1} >= 0 vs r_{t-1} < 0).  Use OLS
    in-sample R² (deterministic, fast, no scipy needed).

    Returns the relative lift, clamped to [0, 1]:
        max(0, (R²_tar - R²_lin) / (R²_lin + ε))
    """
    if returns.size < 30:
        return 0.0
    r = returns
    # Design matrix for AR(2)
    X = np.column_stack([r[1:-1], r[:-2]])   # cols = lag-1, lag-2
    y = r[2:]
    if X.shape[0] < 10:
        return 0.0
    # Linear baseline
    try:
        beta_lin, *_ = np.linalg.lstsq(np.column_stack([np.ones(len(y)), X]), y, rcond=None)
        yhat_lin = beta_lin[0] + X @ beta_lin[1:]
    except Exception:
        return 0.0
    ss_tot = float(np.sum((y - y.mean()) ** 2)) + _EPS
    r2_lin = 1.0 - float(np.sum((y - yhat_lin) ** 2)) / ss_tot
    # Threshold AR: separate slopes for sign of r_{t-1}
    sign1 = (X[:, 0] >= 0).astype(float)
    X_tar = np.column_stack([np.ones(len(y)),
                             X[:, 0] * sign1, X[:, 0] * (1 - sign1),
                             X[:, 1] * sign1, X[:, 1] * (1 - sign1)])
    try:
        beta_tar, *_ = np.linalg.lstsq(X_tar, y, rcond=None)
        yhat_tar = X_tar @ beta_tar
    except Exception:
        return 0.0
    r2_tar = 1.0 - float(np.sum((y - yhat_tar) ** 2)) / ss_tot
    if not np.isfinite(r2_lin) or not np.isfinite(r2_tar):
        return 0.0
    lift = (r2_tar - r2_lin) / (abs(r2_lin) + 0.01)
    return _clamp(lift, 0.0, 1.0)


# =========================================================================
# (3) trend_curvature_pct  —  Local quadratic on smoothed log-price tail
# =========================================================================
def _trend_curvature_pct(closes: np.ndarray, window: int = 20) -> float:
    """Fit  y_{t-i} = a + b·i + c·i²  on the last `window` log-prices.

    Returns  100 · c  (so units are "% curvature per step²").  Smoothed
    log-price uses a centred 5-point moving average — defensive against
    single-tick spikes.
    """
    if closes.size < window + 5:
        return 0.0
    arr = np.asarray(closes, dtype=float)
    arr = arr[np.isfinite(arr) & (arr > 0)]
    if arr.size < window + 5:
        return 0.0
    log_p = np.log(arr[-(window + 4):])
    # 5-pt centred MA (preserves edges via 'valid')
    kernel = np.ones(5) / 5.0
    smoothed = np.convolve(log_p, kernel, mode='valid')
    if smoothed.size < window:
        return 0.0
    y = smoothed[-window:]
    i = np.arange(window, dtype=float)
    # Fit  y = a + b i + c i²
    try:
        coef = np.polyfit(i, y, 2)
    except Exception:
        return 0.0
    c = float(coef[0])
    return _clamp(c * 100.0, -2.0, 2.0)


# =========================================================================
# (4) lead_lag_influence  —  AR vs AR+driver R² lift
# =========================================================================
def _lead_lag_influence(returns: np.ndarray, driver_returns: np.ndarray | None) -> float:
    """Compare an AR(2) baseline against AR(2) + 2 lagged driver
    returns.  Driver is typically a market/sector proxy.  When no
    driver is supplied, returns 0.0 (neutral).
    """
    if driver_returns is None or returns.size < 30:
        return 0.0
    n_pairs = min(returns.size, driver_returns.size)
    if n_pairs < 30:
        return 0.0
    r = returns[-n_pairs:]
    d = driver_returns[-n_pairs:]
    X_ar = np.column_stack([r[1:-1], r[:-2]])
    y = r[2:]
    if X_ar.shape[0] < 10:
        return 0.0
    try:
        Xb = np.column_stack([np.ones(len(y)), X_ar])
        beta_ar, *_ = np.linalg.lstsq(Xb, y, rcond=None)
        yhat_ar = Xb @ beta_ar
        # AR + driver lags (1 and 2)
        Xd = np.column_stack([Xb, d[1:-1], d[:-2]])
        beta_d, *_ = np.linalg.lstsq(Xd, y, rcond=None)
        yhat_d = Xd @ beta_d
    except Exception:
        return 0.0
    ss_tot = float(np.sum((y - y.mean()) ** 2)) + _EPS
    r2_ar = 1.0 - float(np.sum((y - yhat_ar) ** 2)) / ss_tot
    r2_d = 1.0 - float(np.sum((y - yhat_d) ** 2)) / ss_tot
    if not np.isfinite(r2_ar) or not np.isfinite(r2_d):
        return 0.0
    lift = (r2_d - r2_ar) / (abs(r2_ar) + 0.01)
    return _clamp(lift, 0.0, 1.0)


# =========================================================================
# (5) volofvol_regime_score  —  Heuristic HMM on |Δσ|
# =========================================================================
def _volofvol_regime_score(returns: np.ndarray) -> float:
    """Compute rolling 10-day realised vol, then a 2-state HMM-like
    probability that the LAST observation belongs to the high-vol-of-
    vol regime (= top quartile of |Δσ| historically).

    Simplification: instead of a full Viterbi/forward pass we report
        sigmoid( (|Δσ_now| - median) / scale )
    where `scale` = MAD of |Δσ|.  This is monotone in vol-of-vol and
    bounded in [0, 1], which is what the spec asks for.
    """
    if returns.size < 30:
        return 0.0
    r = returns
    # 10-day rolling std
    n_win = 10
    sigmas = np.array([
        float(np.std(r[max(0, i - n_win): i])) for i in range(n_win, r.size + 1)
    ])
    if sigmas.size < 5:
        return 0.0
    dsig = np.abs(np.diff(sigmas))
    if dsig.size < 5:
        return 0.0
    med = float(np.median(dsig))
    mad = float(np.median(np.abs(dsig - med))) + _EPS
    last = float(dsig[-1])
    z = (last - med) / (1.4826 * mad)
    return _clamp(1.0 / (1.0 + math.exp(-z)), 0.0, 1.0)


# =========================================================================
# (6) multiscale_consistency  —  Sign agreement across horizons
# =========================================================================
def _multiscale_consistency(per_horizon_drifts_pct: dict[str, float]) -> float:
    """Average signed agreement across horizons.

    Returns the weighted mean of sign(d_h) with weights matching the
    PDF's "heavier on longer horizons" guidance:
        1h:0.5  5h:0.7  1d:1.0  5d:1.3  20d:1.5

    Accepts horizon keys in either the trading-style form
    ('1h_hold', '5h_hold', ...) or the forward-block form
    ('forward_1h', 'forward_5h', ...) — auto-normalised below.
    """
    weights = {
        '1h_hold':  0.5,
        '5h_hold':  0.7,
        '1d_hold':  1.0,
        '5d_hold':  1.3,
        '20d_hold': 1.5,
    }
    # Phase 26.61d — auto-normalise alternative key form.
    _alias = {
        'forward_1h':  '1h_hold',
        'forward_5h':  '5h_hold',
        'forward_1d':  '1d_hold',
        'forward_5d':  '5d_hold',
        'forward_20d': '20d_hold',
    }
    normalised = {}
    for k, v in (per_horizon_drifts_pct or {}).items():
        canon = _alias.get(k, k)
        normalised[canon] = v
    num = 0.0
    den = 0.0
    for k, w in weights.items():
        v = normalised.get(k)
        if v is None or not np.isfinite(v):
            continue
        a = 1.0 if v > 0 else (-1.0 if v < 0 else 0.0)
        num += w * a
        den += abs(w)
    if den < _EPS:
        return 0.0
    return _clamp(num / den, -1.0, 1.0)


# =========================================================================
# (7) entropy_regime_stability  —  Inverse entropy of recent regime labels
# =========================================================================
def _entropy_regime_stability(returns: np.ndarray) -> float:
    """Encode the last 60 days into "bull / bear / flat" labels using
    a 5-day rolling-mean sign of returns, then report:
        1 - H/log(K)
    where K = 3 labels.
    """
    if returns.size < 30:
        return 0.5
    r = returns[-60:]
    if r.size < 10:
        return 0.5
    win = 5
    means = np.array([
        float(np.mean(r[max(0, i - win): i])) for i in range(win, r.size + 1)
    ])
    threshold = float(np.std(r)) * 0.25
    labels = np.where(means > threshold, 1,
                     np.where(means < -threshold, -1, 0))
    if labels.size < 5:
        return 0.5
    # Empirical PMF
    _, counts = np.unique(labels, return_counts=True)
    p = counts / counts.sum()
    K = 3
    h = -float(np.sum(p * np.log(p + _EPS)))
    return _clamp(1.0 - h / math.log(K), 0.0, 1.0)


# =========================================================================
# (8) drawdown_memory_score  —  Mean post-drawdown forward return
# =========================================================================
def _drawdown_memory_score(closes: np.ndarray, h: int = 5) -> float:
    """E[R_{t..t+h} | DD_t <= -θ]  -  E[R_{t..t+h} | |DD_t| < θ/2]

    θ is chosen as the 25th percentile of historical drawdowns (so
    "large drawdown" tightens automatically for low-vol names).
    Returns the difference in mean forward returns, as a daily-pct
    figure clamped to ±5%.
    """
    if closes.size < 60:
        return 0.0
    arr = np.asarray(closes, dtype=float)
    arr = arr[np.isfinite(arr) & (arr > 0)]
    if arr.size < 60:
        return 0.0
    # Rolling 20-day high
    n_win = 20
    rolling_max = np.maximum.accumulate(arr[-(arr.size - n_win):])  # crude proxy
    if rolling_max.size < arr.size - n_win:
        return 0.0
    # Use simple drawdown = price / running 20-day high - 1
    high = np.array([float(np.max(arr[max(0, i - n_win): i + 1])) for i in range(arr.size)])
    dd = arr / (high + _EPS) - 1.0
    # Forward h-day log return
    log_p = np.log(arr + _EPS)
    fwd = np.empty(arr.size)
    fwd[:] = np.nan
    if arr.size <= h:
        return 0.0
    fwd[:-h] = log_p[h:] - log_p[:-h]
    # Threshold = 25th percentile of dd (most negative)
    valid_dd = dd[np.isfinite(dd)]
    if valid_dd.size < 20:
        return 0.0
    theta = float(np.percentile(valid_dd, 10))  # ~10th percentile = "deep" drawdown
    half_theta = abs(theta) / 2.0
    # Population masks (drop NaN forward returns)
    finite_fwd = np.isfinite(fwd)
    mask_deep = finite_fwd & (dd <= theta)
    mask_calm = finite_fwd & (np.abs(dd) < half_theta)
    if mask_deep.sum() < 3 or mask_calm.sum() < 3:
        return 0.0
    diff_pct = (float(np.mean(fwd[mask_deep])) - float(np.mean(fwd[mask_calm]))) * 100.0
    return _clamp(diff_pct, -5.0, 5.0)


# =========================================================================
# (9) liq_adjusted_signal  —  pred_score × liq_score
# =========================================================================
def _liq_adjusted_signal(predictability_norm: float, liq_norm: float) -> float:
    pred = _clamp(predictability_norm, 0.0, 1.0)
    liq = _clamp(liq_norm, 0.0, 1.0)
    return _clamp(pred * liq, 0.0, 1.0)


def _predictability_norm(returns: np.ndarray) -> float:
    """Convert RQA/MI/spec/LZ-style predictability into a [0,1] score.

    We use compact proxies derived from `returns`:
      * |AR(1)|             — autocorrelation strength
      * |Hurst - 0.5|·2     — long-memory strength
      * 1 - normalised-entropy on quantised returns (= structure)
    """
    if returns.size < 20:
        return 0.5
    r = returns
    # AR(1)
    try:
        c0 = float(np.dot(r[:-1], r[:-1])) + _EPS
        ar1 = float(np.dot(r[:-1], r[1:]) / c0)
    except Exception:
        ar1 = 0.0
    ar1_term = min(1.0, abs(ar1) * 5.0)
    # Cheap Hurst proxy via variance ratio of 1d vs 5d returns
    if r.size >= 30:
        var1 = float(np.var(r))
        r5 = np.add.reduceat(r, np.arange(0, r.size, 5))[: r.size // 5]
        var5 = float(np.var(r5)) if r5.size >= 3 else var1
        ratio = var5 / (5.0 * var1 + _EPS)
        h_term = min(1.0, abs(math.log(max(ratio, _EPS)) / math.log(5.0) + 0.5 - 0.5) * 2.0)
    else:
        h_term = 0.0
    # Entropy on sign-quantised returns
    signs = np.sign(r)
    pos = float(np.mean(signs > 0))
    neg = float(np.mean(signs < 0))
    flat = max(0.0, 1.0 - pos - neg)
    p = np.array([pos, neg, flat])
    p = p[p > 0]
    h = -float(np.sum(p * np.log(p + _EPS)))
    h_norm = h / math.log(3) if p.size > 1 else 0.0
    entropy_term = 1.0 - h_norm
    return _clamp((ar1_term + h_term + entropy_term) / 3.0, 0.0, 1.0)


def _liquidity_norm_from_row(row: dict | None) -> float:
    """Best-effort liquidity score from the existing row payload.

    Tries (in order):
      * row.get('liquidity_score') / 100         (if present, expects 0..100)
      * factor_breakdown.market.dark_pool_proxy  (0..100)
      * fallback 0.5 (neutral)
    """
    if not row:
        return 0.5
    direct = row.get('liquidity_score')
    if isinstance(direct, (int, float)) and direct > 0:
        return _clamp(direct / 100.0, 0.0, 1.0)
    fb = row.get('factor_breakdown') or {}
    market = fb.get('market') or {}
    dp = market.get('dark_pool_proxy') or market.get('dark_pool_attraction') or {}
    if isinstance(dp, dict):
        s = dp.get('score')
        if isinstance(s, (int, float)) and s > 0:
            return _clamp(s / 100.0, 0.0, 1.0)
    return 0.5


# =========================================================================
# (10) ml_residual_edge  —  tiny ridge baseline vs saturating blend
# =========================================================================
def _ml_residual_edge(returns: np.ndarray) -> float:
    """Train a tiny in-sample ridge regression of r_{t+1} on
    [r_t, r_{t-1}, r_{t-4}] vs a saturating nonlinear blend
    (clipped lag-1 + sign-of-lag-2) and report (ML - linear) / σ.

    No external ML libs — pure numpy, deterministic.  Soft-fails to 0
    when history is too short or any matrix is singular.
    """
    if returns.size < 40:
        return 0.0
    r = returns
    X = np.column_stack([r[3:-1], r[2:-2], r[:-4]])
    y = r[4:]
    if X.shape[0] < 20 or X.shape[0] != y.size:
        return 0.0
    # Ridge baseline (small λ)
    lam = 1e-3
    try:
        Xb = np.column_stack([np.ones(len(y)), X])
        XtX = Xb.T @ Xb + lam * np.eye(Xb.shape[1])
        beta_lin = np.linalg.solve(XtX, Xb.T @ y)
        yhat_lin_last = float(beta_lin[0] + np.dot(X[-1], beta_lin[1:]))
    except Exception:
        return 0.0
    # Saturating "ML" blend: clipped lag-1 + sign-of-lag-2 + lag-4 dampened
    yhat_ml_last = (
        np.clip(r[-1], -0.03, 0.03) * 0.5
        + float(np.sign(r[-2])) * 0.5 * abs(r[-2])
        + r[-4] * 0.2
    )
    sigma = float(np.std(r)) + _EPS
    edge = (yhat_ml_last - yhat_lin_last) / sigma
    return _clamp(edge, -3.0, 3.0)


# =========================================================================
# 11–14: Reality-breaker overlays — all degrade to NEUTRAL (0.0) by default
# =========================================================================
def _local_causal_cone_signal(returns: np.ndarray, driver_returns: np.ndarray | None) -> float:
    """Cone-weighted directional driver-field signal.

    Without a true cross-asset graph, we approximate the causal cone
    with the SIGN-CONFIRMED lagged contribution of the driver basket
    over the last 5 lags:
        F = sum_{k=1..5} α_k · driver_return_{t-k} · sign(corr(driver, sym))
    """
    if driver_returns is None or returns.size < 10 or driver_returns.size < 10:
        return 0.0
    n = min(returns.size, driver_returns.size)
    r = returns[-n:]
    d = driver_returns[-n:]
    if n < 20:
        return 0.0
    sigma = float(np.std(r)) + _EPS
    # Sign of contemporaneous correlation
    try:
        rho = float(np.corrcoef(r, d)[0, 1])
        if not np.isfinite(rho):
            rho = 0.0
    except Exception:
        rho = 0.0
    sgn = 1.0 if rho >= 0 else -1.0
    alphas = np.array([0.5, 0.3, 0.15, 0.08, 0.04])
    lags = min(len(alphas), n - 1)
    contribution = float(np.sum(alphas[:lags] * d[-(lags + 1):-1][::-1])) * sgn
    return _clamp(contribution / sigma, -3.0, 3.0)


def _quantum_path_interference_index(returns: np.ndarray) -> float:
    """Mock QPII: generate 30 deterministic GBM scenario paths from
    the trailing μ/σ, assign each a phase ∝ integrated curvature, and
    compute the path-amplitude interference term ÷ classical
    expectation.  Bounded, deterministic, no RNG seed needed in tests.
    """
    if returns.size < 30:
        return 0.0
    r = returns[-60:]
    mu = float(np.mean(r))
    sigma = float(np.std(r)) + _EPS
    n_paths = 30
    horizon = 5
    # Deterministic quasi-random shocks via Sobol-like sign flip
    rng = np.random.RandomState(int(abs(hash(tuple(np.round(r[-10:], 6).tolist()))) % (2**31)))
    shocks = rng.normal(0.0, 1.0, size=(n_paths, horizon))
    # Cumulative returns per path
    paths = np.cumsum(mu + sigma * shocks, axis=1)
    final = paths[:, -1]
    classical = float(np.mean(final))
    sigma_R = float(np.std(final)) + _EPS
    # Phase ∝ integrated curvature (proxy: cumulative second-difference)
    if horizon >= 3:
        d2 = paths[:, 2:] - 2 * paths[:, 1:-1] + paths[:, :-2]
        phi = np.sum(d2, axis=1)
    else:
        phi = paths.sum(axis=1)
    lam = 1.0
    theta = lam * phi
    amps = np.exp(1j * theta)
    # Path-summed amplitude squared, normalised
    coherent = np.abs(np.sum(amps)) ** 2 / (n_paths ** 2)
    # Subtract incoherent baseline (= 1/n_paths for random phases)
    interference = coherent - 1.0 / n_paths
    qpii = (interference * classical) / sigma_R
    return _clamp(qpii, -2.0, 2.0)


def _local_lyapunov_volatility_exponent(returns: np.ndarray, m: int = 3) -> float:
    """Crude local Lyapunov exponent: nearest-neighbour separation
    growth on delay-embedded returns.  Returns the slope, clamped.
    """
    if returns.size < 50:
        return 0.0
    r = returns[-100:]
    n = r.size - (m - 1)
    if n < 20:
        return 0.0
    emb = np.column_stack([r[i: i + n] for i in range(m)])
    # For each point, find its single nearest neighbour (skip i±1 to
    # avoid trivial proximity).
    lambdas = []
    for i in range(n - 5):
        dists = np.linalg.norm(emb - emb[i], axis=1)
        # Mask near-i indices
        for off in (-2, -1, 0, 1, 2):
            j = i + off
            if 0 <= j < n:
                dists[j] = np.inf
        j_star = int(np.argmin(dists))
        if j_star >= n - 5:
            continue
        d0 = float(dists[j_star]) + _EPS
        d1 = float(np.linalg.norm(emb[i + 1] - emb[j_star + 1])) + _EPS
        ld = math.log(d1 / d0)
        if np.isfinite(ld):
            lambdas.append(ld)
    if not lambdas:
        return 0.0
    return _clamp(float(np.mean(lambdas)), -1.0, 1.0)


def _temporal_renormalization_score(per_horizon_drift_to_vol: dict[str, float]) -> float:
    """β(θ) = d θ / d log h  approximated from discrete horizon points.

    Accepts horizon keys in either the trading-style form
    ('1h_hold', '5h_hold', ...) or the forward-block form
    ('forward_1h', 'forward_5h', ...) — auto-normalised below.
    """
    horizon_order = ['1h_hold', '5h_hold', '1d_hold', '5d_hold', '20d_hold']
    _alias = {
        'forward_1h':  '1h_hold',
        'forward_5h':  '5h_hold',
        'forward_1d':  '1d_hold',
        'forward_5d':  '5d_hold',
        'forward_20d': '20d_hold',
    }
    normalised = {}
    for k, v in (per_horizon_drift_to_vol or {}).items():
        canon = _alias.get(k, k)
        normalised[canon] = v
    xs, ys = [], []
    for i, k in enumerate(horizon_order):
        v = normalised.get(k)
        if v is None or not np.isfinite(v):
            continue
        xs.append(float(i))
        ys.append(float(v))
    if len(xs) < 3:
        return 0.0
    try:
        slope = float(np.polyfit(xs, ys, 1)[0])
    except Exception:
        return 0.0
    return _clamp(-abs(slope), -2.0, 2.0)


# =========================================================================
# Top-level builder — compute all 14 metrics for a symbol
# =========================================================================
def compute_predictive_expansion(
    closes: Sequence[float],
    *,
    driver_returns: Sequence[float] | None = None,
    per_horizon_drifts_pct: dict[str, float] | None = None,
    per_horizon_drift_to_vol: dict[str, float] | None = None,
    row: dict | None = None,
    include_reality_breakers: bool = False,
) -> PredictiveExpansionSignals:
    """Compute the Phase 26.60 bundle for a single symbol.

    Parameters
    ----------
    closes
        Daily closes (most-recent last).  Need ≥ 40 for full output.
    driver_returns
        Optional sector/index daily returns aligned by length.  When
        absent, lead_lag_influence and LCC degrade to 0.0.
    per_horizon_drifts_pct
        Dict keyed by horizon ('1h_hold', '5h_hold', ...) with the
        block's `drift_pct` value.  Used by multiscale_consistency.
    per_horizon_drift_to_vol
        Dict keyed by horizon with `drift_pct / sigma_pct`.  Used by
        the reality-breaker TRS overlay.
    row
        Existing snapshot row (for liquidity score lookup).
    include_reality_breakers
        Compute the 4 advanced overlays when True (default False —
        the spec mandates default-OFF for these).
    """
    out = PredictiveExpansionSignals()
    closes_arr = np.asarray(list(closes), dtype=float)
    closes_arr = closes_arr[np.isfinite(closes_arr) & (closes_arr > 0)]
    out.n_obs = int(closes_arr.size)
    if closes_arr.size < _MIN_HISTORY:
        out.notes.append(f'insufficient_history n={closes_arr.size}')
        return out
    rets = _safe_returns(closes_arr)
    if rets.size < _MIN_HISTORY - 1:
        return out

    driver_arr = (
        np.asarray(list(driver_returns), dtype=float)
        if driver_returns is not None and len(driver_returns) > 0
        else None
    )
    drifts = per_horizon_drifts_pct or {}
    drift_to_vol = per_horizon_drift_to_vol or {}

    # Each metric guarded by its own try — never let one bad symbol
    # blow up the whole bundle.
    def _safe(name, fn, *args, default=0.0, **kwargs):
        try:
            v = float(fn(*args, **kwargs))
            if not np.isfinite(v):
                v = float(default)
            setattr(out, name, v)
        except Exception as exc:  # noqa: BLE001
            out.notes.append(f'{name} failed: {exc.__class__.__name__}')
            setattr(out, name, float(default))

    _safe('msm_drift_premium',         _msm_drift_premium, rets)
    _safe('ts_nonlinear_dependence',   _ts_nonlinear_dependence, rets)
    _safe('trend_curvature_pct',       _trend_curvature_pct, closes_arr)
    _safe('lead_lag_influence',        _lead_lag_influence, rets, driver_arr)
    _safe('volofvol_regime_score',     _volofvol_regime_score, rets)
    _safe('multiscale_consistency',    _multiscale_consistency, drifts)
    _safe('entropy_regime_stability',  _entropy_regime_stability, rets)
    _safe('drawdown_memory_score',     _drawdown_memory_score, closes_arr)
    _safe('ml_residual_edge',          _ml_residual_edge, rets)

    # Liquidity-adjusted: derived
    pred_norm = _predictability_norm(rets)
    liq_norm = _liquidity_norm_from_row(row)
    out.predictability_score_norm = pred_norm
    out.liquidity_score_norm = liq_norm
    out.liq_adjusted_signal = _liq_adjusted_signal(pred_norm, liq_norm)

    if include_reality_breakers:
        _safe('local_causal_cone_signal', _local_causal_cone_signal, rets, driver_arr)
        _safe('quantum_path_interference_index', _quantum_path_interference_index, rets)
        _safe('local_lyapunov_volatility_exponent', _local_lyapunov_volatility_exponent, rets)
        _safe('temporal_renormalization_score', _temporal_renormalization_score, drift_to_vol)
        out.reality_breakers_computed = True
    else:
        # Default-OFF: neutral values, no telemetry surface
        out.local_causal_cone_signal = 0.0
        out.quantum_path_interference_index = 0.0
        out.local_lyapunov_volatility_exponent = 0.0
        out.temporal_renormalization_score = 0.0

    out.available = True
    return out


# =========================================================================
# Composite multipliers
# =========================================================================
def _tanh_band(raw: float, gain: float, half_band: float) -> float:
    """Convert a centred raw score into a multiplier in
    [1 - half_band, 1 + half_band] via tanh(raw/gain)."""
    return 1.0 + half_band * math.tanh(raw / gain)


def compute_strategy_v2_rank_multiplier(s: PredictiveExpansionSignals) -> float:
    """strategy_v2_rank_multiplier ∈ [0.6, 1.4].

    Spec raw score:
        0.25·(2·nlDep-1) + 0.20·z(curv) + 0.20·(2·lead-1)
      + 0.25·z(msc)     + 0.10·z(ddMem)
    z(.) uses a soft saturation (tanh) so the mapping is bounded
    without needing population statistics — this is what makes the
    output reproducible for unit tests.
    """
    if not s.available:
        return 1.0
    z_curv = math.tanh(s.trend_curvature_pct / 1.0)         # ±1%/period² is "strong"
    z_msc = math.tanh(s.multiscale_consistency * 2.0)
    z_dd = math.tanh(s.drawdown_memory_score / 1.0)
    raw = (
        0.25 * (2.0 * s.ts_nonlinear_dependence - 1.0)
        + 0.20 * z_curv
        + 0.20 * (2.0 * s.lead_lag_influence - 1.0)
        + 0.25 * z_msc
        + 0.10 * z_dd
    )
    return _clamp(_tanh_band(raw, gain=2.0, half_band=0.4), 0.6, 1.4)


def compute_regime_risk_multiplier(s: PredictiveExpansionSignals) -> float:
    """regime_risk_multiplier ∈ [0.6, 1.4].

    Spec raw score:
        riskScore = 0.6·volofvol + 0.4·(1 - entropy_stability)
        raw       = 0.6·z(msm) - 1.2·(2·riskScore - 1)
    """
    if not s.available:
        return 1.0
    risk_score = (
        0.6 * s.volofvol_regime_score
        + 0.4 * (1.0 - s.entropy_regime_stability)
    )
    z_msm = math.tanh(s.msm_drift_premium / 1.0)            # 1% premium = strong
    raw = 0.6 * z_msm - 1.2 * (2.0 * risk_score - 1.0)
    return _clamp(_tanh_band(raw, gain=2.5, half_band=0.4), 0.6, 1.4)


def compute_liq_kelly_factor(s: PredictiveExpansionSignals) -> float:
    """liq_kelly_factor ∈ [0.7, 1.3].

    Spec:  0.7 + 0.6·liq_adjusted_signal
    """
    if not s.available:
        return 1.0
    return _clamp(0.7 + 0.6 * s.liq_adjusted_signal, 0.7, 1.3)


def compute_ml_rank_multiplier(s: PredictiveExpansionSignals) -> float:
    """ml_rank_multiplier ∈ [0.8, 1.2].

    Spec: bounded mapping of ml_residual_edge via tanh.
    """
    if not s.available:
        return 1.0
    raw = math.tanh(s.ml_residual_edge / 1.0)
    return _clamp(_tanh_band(raw, gain=1.0, half_band=0.2), 0.8, 1.2)


def compute_reality_breaker_multiplier(s: PredictiveExpansionSignals) -> float:
    """reality_breaker_multiplier ∈ [0.5, 1.5].

    Spec raw score:
        0.30·z(LCC) + 0.25·z(QPII) - 0.25·z(LLVE) + 0.20·z(TRS)
    """
    if not s.available:
        return 1.0
    z_lcc = math.tanh(s.local_causal_cone_signal / 1.0)
    z_qpii = math.tanh(s.quantum_path_interference_index / 1.0)
    z_llve = math.tanh(s.local_lyapunov_volatility_exponent / 0.5)
    z_trs = math.tanh(s.temporal_renormalization_score / 0.5)
    raw = 0.30 * z_lcc + 0.25 * z_qpii - 0.25 * z_llve + 0.20 * z_trs
    return _clamp(_tanh_band(raw, gain=2.5, half_band=0.5), 0.5, 1.5)


# =========================================================================
# Horizon-block + per-symbol attach helpers — mirror Lab/Strategy pattern
# =========================================================================
def enrich_horizon_block_predictive(
    *,
    horizon_block: dict,
    signals: PredictiveExpansionSignals,
    include_reality_breakers: bool = False,
) -> dict:
    """Mutate (and return) `horizon_block` with Phase 26.60 fields.

    The HORIZON-LEVEL block carries:
      * The 5 composite multipliers
      * The 10 standard metric VALUES (the same per-horizon for now —
        a future extension can re-fit per horizon)
      * The 4 reality_breaker metric values when explicitly enabled
    """
    if not signals.available:
        # Inject neutral multipliers so downstream code can blindly
        # multiply without "missing key" branches.
        horizon_block.setdefault('strategy_v2_rank_multiplier', 1.0)
        horizon_block.setdefault('regime_risk_multiplier', 1.0)
        horizon_block.setdefault('ml_rank_multiplier', 1.0)
        horizon_block.setdefault('liq_kelly_factor', 1.0)
        horizon_block.setdefault('reality_breaker_multiplier', 1.0)
        return horizon_block

    # Standard 10 metrics
    horizon_block.update({
        'msm_drift_premium':            round(signals.msm_drift_premium, 5),
        'ts_nonlinear_dependence':      round(signals.ts_nonlinear_dependence, 5),
        'trend_curvature_pct':          round(signals.trend_curvature_pct, 5),
        'lead_lag_influence':           round(signals.lead_lag_influence, 5),
        'volofvol_regime_score':        round(signals.volofvol_regime_score, 5),
        'multiscale_consistency':       round(signals.multiscale_consistency, 5),
        'entropy_regime_stability':     round(signals.entropy_regime_stability, 5),
        'drawdown_memory_score':        round(signals.drawdown_memory_score, 5),
        'liq_adjusted_signal':          round(signals.liq_adjusted_signal, 5),
        'ml_residual_edge':             round(signals.ml_residual_edge, 5),
    })

    # Composite multipliers (always present, always clamped).
    # Phase 26.61 — apply user weight overrides (exponent ∈ [0, 2]) from
    # the Metrics Hub.  Defaults are exponent=1 so this is a NO-OP when
    # the user hasn't touched the tuner.  Falls back to identity on any
    # failure so the rest of the pipeline is never impacted.
    sv2 = compute_strategy_v2_rank_multiplier(signals)
    rr = compute_regime_risk_multiplier(signals)
    ml = compute_ml_rank_multiplier(signals)
    liq = compute_liq_kelly_factor(signals)
    try:
        from app.services.metrics_hub_service import (
            apply_multiplier_exponent, load_weights, metric_enabled,
        )
        _weights = load_weights()
        # Per-metric enable mask — zero-out the SIGNAL value before
        # recomputing the composite.  We do this AFTER computing the
        # multiplier so the row payload still surfaces the raw signal
        # value (for diagnostic display), but the multiplier is
        # neutralised when the metric is masked off.
        def _is_masked(name):
            return not metric_enabled(name, _weights)
        # If a structural metric is masked, neutralise the multiplier
        # it feeds rather than the metric value itself (less invasive,
        # and avoids forced recomputation).  This is intentionally
        # conservative — we treat the multiplier mask as a "ranking
        # impact" toggle rather than a "metric blackhole".
        if all(_is_masked(k) for k in (
            'ts_nonlinear_dependence', 'trend_curvature_pct',
            'lead_lag_influence', 'multiscale_consistency',
            'drawdown_memory_score',
        )):
            sv2 = 1.0
        if all(_is_masked(k) for k in (
            'msm_drift_premium', 'volofvol_regime_score',
            'entropy_regime_stability',
        )):
            rr = 1.0
        if _is_masked('ml_residual_edge'):
            ml = 1.0
        if _is_masked('liq_adjusted_signal'):
            liq = 1.0
        # Apply exponents
        sv2 = apply_multiplier_exponent('strategy_v2_rank_multiplier', sv2, _weights)
        rr = apply_multiplier_exponent('regime_risk_multiplier', rr, _weights)
        ml = apply_multiplier_exponent('ml_rank_multiplier', ml, _weights)
        liq = apply_multiplier_exponent('liq_kelly_factor', liq, _weights)
    except Exception:  # noqa: BLE001
        # Weight-override layer must NEVER crash enrichment.
        pass
    horizon_block.update({
        'strategy_v2_rank_multiplier':  round(sv2, 4),
        'regime_risk_multiplier':       round(rr, 4),
        'ml_rank_multiplier':           round(ml, 4),
        'liq_kelly_factor':             round(liq, 4),
    })

    # Reality-breaker block — DEFAULT OFF; only attached when explicitly
    # enabled by the caller.  Frontend reads these only when the
    # Advanced Experimental Mode toggle is ON.
    if include_reality_breakers:
        rb_mult = compute_reality_breaker_multiplier(signals)
        try:
            from app.services.metrics_hub_service import apply_multiplier_exponent as _ame
            rb_mult = _ame('reality_breaker_multiplier', rb_mult)
        except Exception:  # noqa: BLE001
            pass
        horizon_block.update({
            'local_causal_cone_signal':            round(signals.local_causal_cone_signal, 5),
            'quantum_path_interference_index':     round(signals.quantum_path_interference_index, 5),
            'local_lyapunov_volatility_exponent':  round(signals.local_lyapunov_volatility_exponent, 5),
            'temporal_renormalization_score':      round(signals.temporal_renormalization_score, 5),
            'reality_breaker_multiplier':          round(rb_mult, 4),
        })
    else:
        # Neutral RB multiplier so the row's payload is well-formed
        # (frontend treats missing as neutral too — belt + suspenders).
        horizon_block.setdefault('reality_breaker_multiplier', 1.0)

    return horizon_block


def attach_per_symbol_predictive(row: dict, signals: PredictiveExpansionSignals) -> dict:
    """Stamp the per-symbol bundle onto the row under
    `predictive_expansion_signals`."""
    if not signals.available:
        row['predictive_expansion_signals'] = None
        return row
    row['predictive_expansion_signals'] = {
        'n_obs':                                signals.n_obs,
        # Standard 10
        'msm_drift_premium':                    round(signals.msm_drift_premium, 5),
        'ts_nonlinear_dependence':              round(signals.ts_nonlinear_dependence, 5),
        'trend_curvature_pct':                  round(signals.trend_curvature_pct, 5),
        'lead_lag_influence':                   round(signals.lead_lag_influence, 5),
        'volofvol_regime_score':                round(signals.volofvol_regime_score, 5),
        'multiscale_consistency':               round(signals.multiscale_consistency, 5),
        'entropy_regime_stability':             round(signals.entropy_regime_stability, 5),
        'drawdown_memory_score':                round(signals.drawdown_memory_score, 5),
        'liq_adjusted_signal':                  round(signals.liq_adjusted_signal, 5),
        'ml_residual_edge':                     round(signals.ml_residual_edge, 5),
        # Reality breakers (always serialised; frontend hides when off)
        'local_causal_cone_signal':             round(signals.local_causal_cone_signal, 5),
        'quantum_path_interference_index':      round(signals.quantum_path_interference_index, 5),
        'local_lyapunov_volatility_exponent':   round(signals.local_lyapunov_volatility_exponent, 5),
        'temporal_renormalization_score':       round(signals.temporal_renormalization_score, 5),
        # Diagnostics
        'predictability_score_norm':            round(signals.predictability_score_norm, 5),
        'liquidity_score_norm':                 round(signals.liquidity_score_norm, 5),
    }
    return row
