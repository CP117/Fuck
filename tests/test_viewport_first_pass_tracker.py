"""Phase 26.52 — Viewport first-pass tracker.

The priority lane keeps a per-symbol "first-pass completed" stamp so:

  * Symbols that have NEVER been deep-scanned (or whose stamp has
    expired) must get a full `score_symbol_rows(force_full_pass2=True)`
    on the next priority-lane tick.
  * Symbols already deep-scanned this session only get the cheap
    GARCH overlay refresh — the heavy score path is skipped.

This is the "first pass full, subsequent change-driven" requirement
the user articulated in Phase 26.52.  The tests below pin down the
partition function which the priority lane uses to decide what to
deep-score on each tick.
"""
from __future__ import annotations

import time


def test_partition_first_sight_goes_to_first_pass():
    """A symbol the tracker has never seen lands in the first-pass set."""
    from app.services.top10_priority_service import (
        _viewport_partition, reset_viewport_first_pass_tracker,
    )
    reset_viewport_first_pass_tracker()
    first, refresh = _viewport_partition('stocks', ['AAPL', 'TSLA'])
    assert set(first) == {'AAPL', 'TSLA'}
    assert refresh == []


def test_mark_done_moves_symbol_to_refresh_only():
    """Once a symbol is marked done, subsequent partition calls put it in
    the refresh-only set."""
    from app.services.top10_priority_service import (
        _viewport_partition, _mark_viewport_first_pass_done,
        reset_viewport_first_pass_tracker,
    )
    reset_viewport_first_pass_tracker()
    first1, refresh1 = _viewport_partition('stocks', ['AAPL'])
    assert first1 == ['AAPL']
    assert refresh1 == []
    _mark_viewport_first_pass_done('stocks', ['AAPL'])
    first2, refresh2 = _viewport_partition('stocks', ['AAPL'])
    assert first2 == []
    assert refresh2 == ['AAPL']


def test_filter_change_promotes_new_symbols_to_first_pass():
    """When the visible set changes (e.g. user changes filter), the NEW
    symbol that just appeared on-screen must get a fresh first-pass.
    The symbol that stayed visible should remain in refresh-only."""
    from app.services.top10_priority_service import (
        _viewport_partition, _mark_viewport_first_pass_done,
        reset_viewport_first_pass_tracker,
    )
    reset_viewport_first_pass_tracker()
    # Initial: AAPL, TSLA visible -> first pass for both
    first1, _ = _viewport_partition('stocks', ['AAPL', 'TSLA'])
    _mark_viewport_first_pass_done('stocks', first1)
    # Now filter changes: AAPL gone, MSFT new
    first2, refresh2 = _viewport_partition('stocks', ['TSLA', 'MSFT'])
    assert 'MSFT' in first2, 'New filter-promoted symbol must hit first pass'
    assert 'TSLA' in refresh2, 'Previously-deep-scanned symbol stays refresh-only'


def test_tracker_per_market_isolation():
    """Stocks and crypto don't share the tracker."""
    from app.services.top10_priority_service import (
        _viewport_partition, _mark_viewport_first_pass_done,
        reset_viewport_first_pass_tracker,
    )
    reset_viewport_first_pass_tracker()
    _mark_viewport_first_pass_done('stocks', ['AAPL'])
    first, refresh = _viewport_partition('crypto', ['AAPL'])
    # AAPL was only stamped on stocks; the crypto bucket has never seen
    # it -> goes to first pass.
    assert first == ['AAPL']


def test_get_status_exposes_viewport_tracker():
    """Operator telemetry: the priority-lane status payload must surface
    the tracker's stats so we can verify the lane behaviour in the
    field."""
    from app.services.top10_priority_service import (
        _mark_viewport_first_pass_done, reset_viewport_first_pass_tracker,
        get_status, get_viewport_tracker_stats,
    )
    reset_viewport_first_pass_tracker()
    _mark_viewport_first_pass_done('stocks', ['AAPL', 'TSLA', 'MSFT'])
    stats = get_viewport_tracker_stats()
    assert stats['tracked_total'] == 3
    assert any(r['symbol'] == 'AAPL' for r in stats['recent_first_pass'])
    # Telemetry also surfaces inside the broader status payload
    status = get_status()
    assert 'viewport_first_pass' in status
    assert status['viewport_first_pass']['tracked_total'] == 3
