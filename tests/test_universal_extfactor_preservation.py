"""Phase 26.52 — Universal extended-factor preservation.

The bug: D-ranked stocks (those never promoted to Pass-2 full scoring)
stay at `_score_depth='cheap'` forever.  The previous merge logic in
`upsert_rows` only preserved extended factors when the OLD row was
'full' and the new one 'cheap' — leaving D-ranked rows in a loop where
each cheap-on-cheap tick wiped any real factor data accumulated from
a prior deep refresh.

The fix: preservation is universal — whenever the incoming row carries
a falsy/zero value for an extended factor and the existing row holds
real data, the real data wins regardless of `_score_depth` labels.
"""
from __future__ import annotations


def _make_row(symbol, score_depth='cheap', **overrides):
    base = {
        'symbol': symbol,
        'final_score': 50.0,
        'rating': 'available',
        'direction': 'Bull',
        'last_price': 100.0,
        'options_chain_size': 0,
        'data_provider': 'test',
        'data_freshness': 'fresh',
        'passes_completed': 1,
        '_score_depth': score_depth,
        'algorithm_ratings': {},
        'factor_breakdown': {
            'ratings': {},
            'market': {},
        },
    }
    base.update(overrides)
    return base


def _with_market(row, market):
    row['factor_breakdown'] = {
        'ratings': {},
        'market': market,
    }
    return row


def test_cheap_on_cheap_preserves_extended_factors_when_new_is_zero():
    """D-ranked path: existing row is cheap with real factors (e.g.
    from a manual deep refresh earlier), new tick is cheap with all-
    zero factors -> real data must survive."""
    from app.services.snapshot_store import (
        upsert_rows, lookup_snapshot_row, _snapshot,
    )
    _snapshot.setdefault('stocks', {}).clear()

    # 1) D-ranked row at cheap depth with real institutional / options /
    #    dark-pool data (e.g. lifted from a prior deep refresh).
    initial = _with_market(_make_row('DRANK1', score_depth='cheap'), {
        'institutional_confluence':  {'score': 55.0, 'rating': 'Moderate'},
        'options_positioning':       {'score': 62.0, 'rating': 'Strong'},
        'dark_pool_attraction':      {'score': 48.0, 'rating': 'Moderate'},
        'reaction_clustering':       {'score': 50.0, 'rating': 'Moderate'},
        'volume_sentiment':          {'score': 51.5, 'rating': 'Moderate'},
        'institutional_order_block': {'score': 45.0, 'rating': 'Moderate'},
        'trend_volume_delta':        21.0,
    })
    upsert_rows('stocks', [initial])

    # 2) Next tick: still cheap, zeros for every extended factor.
    zero_tick = _with_market(_make_row('DRANK1', score_depth='cheap', last_price=101.0), {
        'institutional_confluence':  {'score': 0.0, 'rating': '\u2014'},
        'options_positioning':       {'score': 0.0, 'rating': '\u2014'},
        'dark_pool_attraction':      {'score': 0.0, 'rating': '\u2014'},
        'reaction_clustering':       {'score': 0.0, 'rating': '\u2014'},
        'volume_sentiment':          {'score': 0.0, 'rating': '\u2014'},
        'institutional_order_block': {'score': 0.0, 'rating': '\u2014'},
        'trend_volume_delta':        0.0,
    })
    upsert_rows('stocks', [zero_tick])

    after = lookup_snapshot_row('DRANK1', 'stocks')
    mkt = after['factor_breakdown']['market']
    assert after['last_price'] == 101.0  # new price wins
    # D-ranked stocks must NOT drop extended metrics to zero
    assert mkt['institutional_confluence']['score'] == 55.0, \
        'D-ranked: institutional_confluence wiped to zero'
    assert mkt['options_positioning']['score'] == 62.0, \
        'D-ranked: options_positioning wiped to zero'
    assert mkt['dark_pool_attraction']['score'] == 48.0, \
        'D-ranked: dark_pool_attraction wiped to zero'
    assert mkt['trend_volume_delta'] == 21.0, \
        'D-ranked: trend_volume_delta wiped to zero'


def test_real_data_can_overwrite_old_real_data_regardless_of_depth():
    """Sanity check: a new cheap tick with REAL non-zero factor data
    is allowed to replace the stored data.  Preservation only fires
    when the new value is falsy/zero."""
    from app.services.snapshot_store import (
        upsert_rows, lookup_snapshot_row, _snapshot,
    )
    _snapshot.setdefault('stocks', {}).clear()
    initial = _with_market(_make_row('UP1'), {
        'institutional_confluence': {'score': 50.0, 'rating': 'Moderate'},
    })
    upsert_rows('stocks', [initial])
    new = _with_market(_make_row('UP1', last_price=102.0), {
        'institutional_confluence': {'score': 78.0, 'rating': 'Strong'},
    })
    upsert_rows('stocks', [new])
    after = lookup_snapshot_row('UP1', 'stocks')
    assert after['factor_breakdown']['market']['institutional_confluence']['score'] == 78.0
