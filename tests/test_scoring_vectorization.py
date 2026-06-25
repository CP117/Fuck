"""Parity tests for the Tier 2.1 NumPy-vectorized indicator helpers.

The vectorized versions live alongside the legacy scalar implementations
in `app/services/scoring_service.py`. We use random-but-seeded synthetic
price/volume data to check that the vectorized helpers agree with the
legacy ones to within 1e-9 absolute error (float reordering inside the
EMA recursion is the only source of divergence).
"""
import math
import random

import pytest

from app.services.scoring_service import (
    _ema_series,
    _np_ema_full,
    _np_ema_scalar,
    _np_percent_rank,
    _np_rolling_mean,
    _np_rolling_std,
    _percent_rank,
    _rolling_mean,
    _rolling_std,
    institutional_confluence_factor,
)


def _synthetic_prices(n: int, seed: int = 42) -> list[float]:
    """Return a synthetic price walk of length n, deterministic given seed."""
    rng = random.Random(seed)
    p = 100.0
    out = []
    for _ in range(n):
        p = max(0.5, p * (1.0 + rng.uniform(-0.02, 0.02)))
        out.append(p)
    return out


def _almost_equal(a: float, b: float, tol: float = 1e-9) -> bool:
    return math.isclose(a, b, abs_tol=tol, rel_tol=1e-9)


@pytest.mark.parametrize("n,length", [(10, 14), (60, 14), (60, 20), (100, 50)])
def test_ema_scalar_parity(n, length):
    vals = _synthetic_prices(n)
    legacy = _ema_series(vals, length)
    vector = _np_ema_scalar(vals, length)
    assert _almost_equal(legacy, vector), (legacy, vector)


def test_ema_scalar_empty():
    assert _np_ema_scalar([], 14) == 0.0
    assert _np_ema_scalar(None, 14) == 0.0


def test_rolling_mean_parity():
    for seed in (1, 7, 99):
        vals = _synthetic_prices(50, seed=seed)
        assert _almost_equal(_rolling_mean(vals), _np_rolling_mean(vals))


def test_rolling_mean_with_nones():
    vals = [1.0, None, 3.0, None, 5.0]
    # Legacy filters Nones via safe_float
    assert _almost_equal(_rolling_mean(vals), _np_rolling_mean(vals))


def test_rolling_std_parity():
    for seed in (2, 22, 222):
        vals = _synthetic_prices(80, seed=seed)
        assert _almost_equal(_rolling_std(vals), _np_rolling_std(vals))


def test_rolling_std_short_input():
    assert _np_rolling_std([]) == 0.0
    assert _np_rolling_std([5.0]) == 0.0
    assert _almost_equal(_rolling_std([1.0, 3.0]), _np_rolling_std([1.0, 3.0]))


def test_percent_rank_parity():
    vals = _synthetic_prices(120, seed=13)
    for probe in (vals[0], vals[len(vals) // 2], vals[-1], 0.0, 1e9):
        assert _almost_equal(_percent_rank(probe, vals), _np_percent_rank(probe, vals))


def test_percent_rank_empty():
    assert _np_percent_rank(50.0, []) == 50.0


def test_ema_full_matches_expanding_listcomp():
    """The expanding-window EMA listcomp the legacy code used (now removed)
    should match the vectorized cumulative EMA series at every index."""
    vals = _synthetic_prices(60, seed=4)
    legacy_full = [_ema_series(vals[: i + 1], 14) for i in range(len(vals))]
    vector_full = _np_ema_full(vals, 14)
    assert len(legacy_full) == len(vector_full)
    for a, b in zip(legacy_full, vector_full):
        assert _almost_equal(a, float(b)), (a, b)


def test_institutional_confluence_runs_on_short_history():
    """Smoke test: the factor function must still produce a complete payload
    on a typical 100-bar daily-history slice without raising.
    """
    closes = _synthetic_prices(100, seed=11)
    highs = [c * 1.01 for c in closes]
    lows = [c * 0.99 for c in closes]
    opens = [c for c in closes]
    vols = [10_000.0 + i * 50.0 for i in range(len(closes))]

    class _FakeHist:
        def __init__(self, data):
            self._data = data

        def __contains__(self, key):
            return key in self._data

        def __getitem__(self, key):
            class _Series:
                def __init__(self, vals):
                    self._vals = vals

                def dropna(self):
                    return self

                def astype(self, _t):
                    return self

                def tolist(self):
                    return list(self._vals)

            return _Series(self._data[key])

    hist = _FakeHist({
        'Close': closes, 'High': highs, 'Low': lows,
        'Open': opens, 'Volume': vols,
    })
    out = institutional_confluence_factor('TEST', {'averageVolume': 12_000}, hist)
    assert 'score' in out
    assert 'rrg' in out and 'rs_ratio' in out['rrg']
    assert 'regime' in out and 'atr_rank_pct' in out['regime']
    assert 'flow' in out and 'volume_zscore' in out['flow']
    # Score must be a finite float in [0,100]
    assert 0.0 <= out['score'] <= 100.0
