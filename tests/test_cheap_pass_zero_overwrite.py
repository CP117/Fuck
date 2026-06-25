"""Phase 26.51 — Regression: extended factor families must NOT be
wiped to zero when a cheap-pass tick re-upserts a previously
full-scored row.

The bug: cheap-pass scoring writes `0.0` for every extended factor
(trend_volume_delta, institutional_confluence, options_positioning,
institutional_order_block, dark_pool_attraction, volume_sentiment,
reaction_clustering, etc.).  The merge logic in `upsert_rows` was
preserving the old value only when the new row OMITTED the key —
but cheap pass always WRITES it (as 0.0), so the merge never fired
and real data got overwritten with zeros on every tick.

Fix: also preserve when the new row supplied a falsy/zero value
where the old row had real data.
"""
from __future__ import annotations


def _make_full_row(symbol: str) -> dict:
    return {
        'symbol': symbol,
        'final_score': 75.0,
        'rating': 'available',
        'direction': 'Bull',
        'last_price': 100.0,
        'options_chain_size': 0,
        'data_provider': 'test',
        'data_freshness': 'fresh',
        'passes_completed': 2,
        '_score_depth': 'full',
        'algorithm_ratings': {},
        'factor_breakdown': {
            'ratings': {},
            'market': {
                'institutional_confluence':  {'score': 62.5, 'rating': 'Strong'},
                'options_positioning':       {'score': 71.2, 'rating': 'Strong'},
                'dark_pool_attraction':      {'score': 55.0, 'rating': 'Moderate'},
                'institutional_order_block': {'score': 48.3, 'rating': 'Moderate'},
                'reaction_clustering':       {'score': 60.0, 'rating': 'Moderate'},
                'volume_sentiment':          {'score': 65.5, 'rating': 'Strong'},
                'trend_volume_delta':        42.5,
                'effort_vs_result':          0.85,
            },
        },
    }


def _make_cheap_zero_row(symbol: str) -> dict:
    """Mimics what cheap-pass scoring actually emits for a row: zero
    values for every extended factor."""
    return {
        'symbol': symbol,
        'final_score': 50.0,
        'rating': 'available',
        'direction': 'Bull',
        'last_price': 101.0,  # new price tick
        'options_chain_size': 0,
        'data_provider': 'test',
        'data_freshness': 'fresh',
        'passes_completed': 1,
        '_score_depth': 'cheap',
        'algorithm_ratings': {},
        'factor_breakdown': {
            'ratings': {},
            'market': {
                'institutional_confluence':  {'score': 0.0, 'rating': '—'},
                'options_positioning':       {'score': 0.0, 'rating': '—'},
                'dark_pool_attraction':      {'score': 0.0, 'rating': '—'},
                'institutional_order_block': {'score': 0.0, 'rating': '—'},
                'reaction_clustering':       {'score': 0.0, 'rating': '—'},
                'volume_sentiment':          {'score': 0.0, 'rating': '—'},
                'trend_volume_delta':        0.0,
                'effort_vs_result':          0.0,
            },
        },
    }


def test_cheap_pass_zeros_dont_wipe_full_row_factors():
    from app.services.snapshot_store import (
        upsert_rows, lookup_snapshot_row, _snapshot,
    )
    _snapshot.setdefault('stocks', {}).clear()
    # 1) Initial full-pass upsert.
    upsert_rows('stocks', [_make_full_row('TESTSYM')])
    before = lookup_snapshot_row('TESTSYM', 'stocks')
    mkt = before['factor_breakdown']['market']
    assert mkt['institutional_confluence']['score'] == 62.5
    assert mkt['trend_volume_delta'] == 42.5

    # 2) Cheap-pass upsert with zero values — must NOT wipe the real data.
    upsert_rows('stocks', [_make_cheap_zero_row('TESTSYM')])
    after = lookup_snapshot_row('TESTSYM', 'stocks')
    mkt2 = after['factor_breakdown']['market']

    # New price tick should win
    assert after['last_price'] == 101.0

    # Extended factor families must be preserved.
    assert mkt2['institutional_confluence']['score'] == 62.5, \
        'institutional_confluence wiped to zero by cheap-pass upsert'
    assert mkt2['options_positioning']['score'] == 71.2, \
        'options_positioning wiped to zero'
    assert mkt2['dark_pool_attraction']['score'] == 55.0, \
        'dark_pool_attraction wiped to zero'
    assert mkt2['institutional_order_block']['score'] == 48.3, \
        'institutional_order_block wiped to zero'
    assert mkt2['reaction_clustering']['score'] == 60.0, \
        'reaction_clustering wiped to zero'
    assert mkt2['volume_sentiment']['score'] == 65.5, \
        'volume_sentiment wiped to zero'
    assert mkt2['trend_volume_delta'] == 42.5, \
        'trend_volume_delta wiped to zero'


def test_full_pass_real_data_overrides_old_full_data():
    """A new full-pass with REAL non-zero values must replace the old full data."""
    from app.services.snapshot_store import (
        upsert_rows, lookup_snapshot_row, _snapshot,
    )
    _snapshot.setdefault('stocks', {}).clear()
    upsert_rows('stocks', [_make_full_row('TESTSYM2')])
    fresh = _make_full_row('TESTSYM2')
    fresh['factor_breakdown']['market']['institutional_confluence']['score'] = 88.0
    upsert_rows('stocks', [fresh])
    after = lookup_snapshot_row('TESTSYM2', 'stocks')
    assert after['factor_breakdown']['market']['institutional_confluence']['score'] == 88.0
