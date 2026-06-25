"""Phase 26.50 — Regression: `_extract_factor_scores()` must work for
cheap-pass rows (which carry factor scores under
`factor_breakdown.ratings.{family}.score`, NOT under
`algorithm_ratings.{family}.score` — `algorithm_ratings` is only
synthesised by `normalize_result_row` AT API OUTPUT TIME, after the
scoring pipeline has already called `attach_forward_metrics_fast`).

The bug: every cheap-pass row got `forward_metrics = None` because
`_extract_factor_scores` only looked at `algorithm_ratings`, which is
empty on freshly-scored cheap rows.  Result: every row below the
top-N% pass-2 promotion cutoff was invisible to Future Mode (empty
F-Dir, F-P(up), F-Drift, F-Kelly, F-Regime, F-VaR cells).
"""
from __future__ import annotations


def test_extract_factor_scores_reads_factor_breakdown_ratings():
    """A row with ONLY factor_breakdown.ratings (no algorithm_ratings)
    must produce a non-empty factor_scores dict."""
    from app.services.future_mode_service import _extract_factor_scores
    cheap_row = {
        'symbol': 'TEST',
        'factor_breakdown': {
            'ratings': {
                'momentum':  {'score': 63.34, 'rating': 'Moderate'},
                'quality':   {'score': 44.75, 'rating': 'Weak'},
                'trend':     {'score': 60.67, 'rating': 'Moderate'},
                'stability': {'score': 54.13, 'rating': 'Weak'},
            },
        },
    }
    scores = _extract_factor_scores(cheap_row)
    assert 'momentum'  in scores and scores['momentum']  == 63.34
    assert 'quality'   in scores and scores['quality']   == 44.75
    assert 'trend'     in scores and scores['trend']     == 60.67
    assert 'stability' in scores and scores['stability'] == 54.13


def test_extract_factor_scores_prefers_algorithm_ratings_when_both_present():
    """If both fields are present, algorithm_ratings wins (it's the
    canonical source on full-pass rows after normalize_result_row)."""
    from app.services.future_mode_service import _extract_factor_scores
    row = {
        'symbol': 'TEST',
        'algorithm_ratings': {
            'momentum':  {'score': 99.0},
            'quality':   {'score': 88.0},
            'trend':     {'score': 77.0},
            'stability': {'score': 66.0},
        },
        'factor_breakdown': {
            'ratings': {
                'momentum':  {'score':  1.0},
                'quality':   {'score':  2.0},
                'trend':     {'score':  3.0},
                'stability': {'score':  4.0},
            },
        },
    }
    scores = _extract_factor_scores(row)
    assert scores['momentum']  == 99.0
    assert scores['quality']   == 88.0
    assert scores['trend']     == 77.0
    assert scores['stability'] == 66.0


def test_attach_forward_metrics_fast_populates_cheap_pass_rows():
    """End-to-end: a cheap-pass-shaped row (no algorithm_ratings, only
    factor_breakdown.ratings) must come out of attach_forward_metrics_fast
    with a non-None `forward_metrics` payload covering all 5 horizons."""
    from app.services.future_mode_service import attach_forward_metrics_fast
    cheap_row = {
        'symbol': 'CHEAPTEST',
        'final_score': 60.0,
        'final_direction': 'Bull',
        'factor_breakdown': {
            'ratings': {
                'momentum':  {'score': 55.0},
                'quality':   {'score': 60.0},
                'trend':     {'score': 65.0},
                'stability': {'score': 50.0},
            },
            'market': {'last_price': 100.0, 'previous_close': 99.5},
            'depth': 'cheap',
        },
        '_score_depth': 'cheap',
        'atr_pct': 1.8,
    }
    attach_forward_metrics_fast(cheap_row)
    fm = cheap_row.get('forward_metrics')
    assert fm is not None, "forward_metrics should NOT be None for cheap-pass rows"
    assert isinstance(fm, dict)
    for key in ('forward_1h', 'forward_5h', 'forward_1d', 'forward_5d', 'forward_20d'):
        assert key in fm, f"missing horizon {key}"
        block = fm[key]
        assert block.get('tier') == 'fast'
        # Cornish-Fisher overlay may bail when daily history is unavailable;
        # the *minimum* contract is direction + kelly fields.
        assert 'direction' in block or 'direction_cf' in block
        # kelly_rank or effective_kelly_rank must be present so the
        # leaderboard can sort on it under Future Mode.
        assert 'kelly_rank' in block or 'effective_kelly_rank' in block, (
            f"missing kelly rank on {key}"
        )
