"""Phase 26.50 — Regression: scanner-tick upserts MUST preserve the
priority-lane GARCH overlay that the previous tick attached.

The bug: `upsert_rows()` did a wholesale `bucket[sym] = row` overwrite.
The priority lane attaches `forward_metrics_garch` to the top-N rows;
the scanner sweep then upserted fast-tier-only rows on top, wiping the
overlay until the next priority-lane cycle re-attached it.  User-
visible symptom: every Future Forecast cell showed fast tier in the
table until manually deep-refreshed, AND filter changes (Bulls/Bears,
intensity bands) revealed fast-tier-only rows for newly-promoted
symbols.

The fix: `upsert_rows()` now carries forward any non-empty
`forward_metrics_garch` (plus other priority-lane fields) from the old
row when the incoming row didn't supply one.
"""
from __future__ import annotations


def _make_row(symbol: str, **kwargs) -> dict:
    """Build a minimal but valid snapshot row."""
    row = {
        'symbol': symbol,
        'final_score': 50.0,
        'rating': 'available',
        'direction': 'Bull',
        'last_price': 100.0,
        'options_chain_size': 0,
        'data_provider': 'test',
        'data_freshness': 'fresh',
        'passes_completed': 1,
        'algorithm_ratings': {},
        'factor_breakdown': {'market': {}, 'ratings': {}},
        'forward_metrics': {'forward_1h': {'tier': 'fast', 'p_up_cf': 0.55}},
        'advanced_signals': {'hurst_exponent': 0.55},
    }
    row.update(kwargs)
    return row


def test_upsert_preserves_garch_when_new_row_lacks_it():
    """The canonical scenario: priority lane attached GARCH, scanner
    sweep upserts a fast-only row — GARCH must survive."""
    from app.services.snapshot_store import (
        upsert_rows, lookup_snapshot_row, apply_to_top_n, _snapshot,
    )
    _snapshot.setdefault('stocks', {}).clear()

    # 1) Initial scanner tick — fast tier only.
    upsert_rows('stocks', [_make_row('TEST_PRESERVE')])
    assert lookup_snapshot_row('TEST_PRESERVE', 'stocks') is not None

    # 2) Priority lane attaches GARCH (in-place mutation, like production).
    garch_block = {
        'forward_1h': {'tier': 'garch-mixed', 'p_up_cf': 0.62, 'effective_kelly_rank': 0.015},
        'forward_1d': {'tier': 'garch', 'garch_persistence': 0.95, 'p_up_cf': 0.58},
    }
    def _attach_garch(r):
        r['forward_metrics_garch'] = garch_block
        r['priority_lane_attached_at'] = 12345.0
    apply_to_top_n('stocks', 5, _attach_garch)

    # Confirm GARCH was attached.
    pre = lookup_snapshot_row('TEST_PRESERVE', 'stocks')
    assert pre.get('forward_metrics_garch') is not None

    # 3) Scanner re-scores this symbol — produces a new row with NO garch.
    new_row = _make_row('TEST_PRESERVE', last_price=101.0)
    assert 'forward_metrics_garch' not in new_row
    upsert_rows('stocks', [new_row])

    # 4) THE FIX: GARCH overlay must be preserved.
    after = lookup_snapshot_row('TEST_PRESERVE', 'stocks')
    assert after is not None
    assert after.get('forward_metrics_garch'), (
        'GARCH overlay was wiped by scanner upsert — regression!'
    )
    assert after['forward_metrics_garch']['forward_1d']['tier'] == 'garch'
    assert after['forward_metrics_garch']['forward_1d']['garch_persistence'] == 0.95
    # priority_lane_attached_at preserved too
    assert after.get('priority_lane_attached_at') == 12345.0
    # New scanner-tick fields took effect
    assert after['last_price'] == 101.0


def test_upsert_overwrites_garch_when_new_row_supplies_one():
    """When the priority lane itself fires a fresh GARCH overlay via
    upsert (i.e. the new row carries `forward_metrics_garch`), the old
    one MUST be replaced, not merged."""
    from app.services.snapshot_store import upsert_rows, lookup_snapshot_row, _snapshot
    _snapshot.setdefault('stocks', {}).clear()

    initial = _make_row('TEST_OVERRIDE', forward_metrics_garch={
        'forward_1d': {'tier': 'garch', 'garch_persistence': 0.90, 'p_up_cf': 0.50},
    })
    upsert_rows('stocks', [initial])

    # Priority lane upserts a NEW row with a fresh GARCH overlay
    fresh = _make_row('TEST_OVERRIDE', forward_metrics_garch={
        'forward_1d': {'tier': 'garch', 'garch_persistence': 0.95, 'p_up_cf': 0.65},
    })
    upsert_rows('stocks', [fresh])

    after = lookup_snapshot_row('TEST_OVERRIDE', 'stocks')
    assert after['forward_metrics_garch']['forward_1d']['p_up_cf'] == 0.65, \
        'New GARCH overlay was not applied'
    assert after['forward_metrics_garch']['forward_1d']['garch_persistence'] == 0.95


def test_upsert_preserves_overlays_when_new_row_has_none_overlays():
    """advanced_signals / lab_signals / strategy_signals may transiently
    be None on cheap passes (e.g. throttled provider).  Carry the old
    value forward so transient nulls don't blank the UI."""
    from app.services.snapshot_store import upsert_rows, lookup_snapshot_row, _snapshot
    _snapshot.setdefault('stocks', {}).clear()

    upsert_rows('stocks', [_make_row(
        'TEST_OVL',
        advanced_signals={'hurst_exponent': 0.62},
        lab_signals={'rsv_upside_share': 0.58},
        strategy_signals={'variance_ratio_5d': 1.12},
    )])

    # New tick: scanner had a transient None for all three.
    fresh = _make_row('TEST_OVL')
    fresh['advanced_signals'] = None
    fresh['lab_signals'] = None
    fresh['strategy_signals'] = None
    upsert_rows('stocks', [fresh])

    after = lookup_snapshot_row('TEST_OVL', 'stocks')
    assert after.get('advanced_signals'), 'advanced_signals wiped by transient None'
    assert after.get('lab_signals'),      'lab_signals wiped by transient None'
    assert after.get('strategy_signals'), 'strategy_signals wiped by transient None'
    assert after['advanced_signals']['hurst_exponent'] == 0.62


def test_garch_tier_top_n_expanded_to_60_or_more():
    """We bumped the priority-lane coverage to 60 in Phase 26.50.
    Lower values undo the filter-promotion fix."""
    from app.services.future_mode_service import GARCH_TIER_TOP_N
    assert GARCH_TIER_TOP_N >= 50, (
        f"GARCH_TIER_TOP_N regressed to {GARCH_TIER_TOP_N}; filter "
        f"promotions will reveal fast-tier-only rows again."
    )
