"""Phase 26.18.f — regulatory-row eviction protection regression test.

The bug: `_evict_if_oversized` checked `row['regulatory']` (top-level
key), but that key is only attached by `_build_thin_row()` when callers
request `compact=true` reads. Stored bucket rows carry the regulatory
signal under `factor_breakdown.market.regulatory_signal` — so the check
always read `{}` and the "protect insider-flagged rows from eviction"
behaviour was effectively disabled, causing the symptom

    "stocks flagged due to insider events appear for a tick and then
     disappear the very next tick"

This test reproduces the symptom by stuffing a bucket OVER its cap and
asserting that a regulatory-flagged row in the stored shape survives
eviction while non-flagged rows of the same score do not.
"""
from __future__ import annotations

import pytest


def _make_row(symbol: str, score: float, has_reg: bool = False, refreshed_at: float = 0.0):
    """Build a row in the SHAPE that `upsert_rows` actually stores — i.e.
    with `factor_breakdown.market.regulatory_signal` when flagged, NOT a
    top-level `regulatory` key.
    """
    row = {
        'symbol': symbol,
        'name': symbol,
        'exchange': 'NASDAQ',
        'final_score': float(score),
        'tier': 'B',
        'final_direction': 'Bullish',
        'factor_breakdown': {
            'final_score': float(score),
            'tier': 'B',
            'direction': 'Bullish',
            'market': {'source': 'test'},
        },
        '_snapshot_refreshed_at': refreshed_at,
    }
    if has_reg:
        row['factor_breakdown']['market']['regulatory_signal'] = {
            'applied_delta': 1.5,
            'direction': 'up',
            'event_count': 2,
        }
    return row


def test_regulatory_flagged_rows_survive_eviction(monkeypatch):
    """Eviction should drop NON-flagged low-score rows BEFORE any flagged
    row, regardless of whether the flagged row's score is lower.
    """
    from app.services import snapshot_store as ss

    # Force a tiny cap so we can stage an over-cap bucket quickly.
    monkeypatch.setattr(ss, '_bucket_limit', lambda market: 3)

    # Start fresh.
    ss.clear_snapshot('stocks')

    # 5 rows for a cap of 3 -> 2 evictions required.
    # REG row has a LOWER score than the two top non-flagged rows so the
    # test fails the moment we revert to score-only eviction (regression
    # guard for the bug).
    rows = [
        _make_row('AAA', 90.0, has_reg=False, refreshed_at=1.0),  # top non-reg
        _make_row('BBB', 85.0, has_reg=False, refreshed_at=2.0),
        _make_row('CCC', 80.0, has_reg=False, refreshed_at=3.0),  # mid
        _make_row('DDD', 70.0, has_reg=False, refreshed_at=4.0),  # low non-reg
        _make_row('REG', 55.0, has_reg=True,  refreshed_at=5.0),  # LOWEST score but flagged
    ]
    ss.upsert_rows('stocks', rows)

    snap = ss.get_snapshot('stocks', limit=10, compact=False)
    results = snap.get('results') or []
    syms = {r.get('symbol') for r in results}
    assert 'REG' in syms, (
        'regulatory-flagged row was evicted despite lower-score non-flagged rows being present; '
        f'survivors={syms!r}'
    )
    assert len(results) == 3, f'expected 3 survivors at cap=3, got {len(results)}'
    # The non-flagged rows that survived must be the two highest-scored
    # ones (AAA, BBB). DDD (score 70) should have been evicted because
    # the protection saved REG instead.
    assert syms == {'AAA', 'BBB', 'REG'}, (
        f'unexpected survivor set after eviction: {syms!r}'
    )


def test_regulatory_protection_handles_top_level_key_too():
    """Belt-and-suspenders: future code that pre-attaches a top-level
    `regulatory` key on stored rows should ALSO get protection.
    """
    from app.services import snapshot_store as ss

    # Synthesize via the private helper to bypass the upsert path.
    row_with_top_level = {
        'final_score': 50.0,
        'regulatory': {'applied_delta': 1.2, 'direction': 'up'},
        'factor_breakdown': {},
    }
    bucket = {
        'A': {'final_score': 90.0, 'factor_breakdown': {}, '_snapshot_refreshed_at': 1.0},
        'B': {'final_score': 80.0, 'factor_breakdown': {}, '_snapshot_refreshed_at': 2.0},
        'C': {'final_score': 70.0, 'factor_breakdown': {}, '_snapshot_refreshed_at': 3.0},
        'TOP_REG': row_with_top_level,
    }
    # Hard-set the limit by monkey-patching to force eviction.
    import app.services.snapshot_store as _ss
    original_limit = _ss._bucket_limit
    _ss._bucket_limit = lambda _m: 3
    try:
        evicted = _ss._evict_if_oversized('stocks', bucket)
    finally:
        _ss._bucket_limit = original_limit

    assert evicted == 1, f'expected 1 eviction, got {evicted}'
    assert 'TOP_REG' in bucket, 'top-level-key regulatory row was evicted despite protection'


def test_signal_below_threshold_is_not_protected():
    """A `regulatory_signal` with sub-0.5 applied_delta should NOT count
    as flagged — we don't want every row that ever sniffed a stale insider
    record to clog the bucket cap.
    """
    from app.services import snapshot_store as ss

    bucket = {
        'A':    {'final_score': 90.0, '_snapshot_refreshed_at': 1.0, 'factor_breakdown': {}},
        'B':    {'final_score': 80.0, '_snapshot_refreshed_at': 2.0, 'factor_breakdown': {}},
        'WEAK': {
            'final_score': 50.0,
            '_snapshot_refreshed_at': 3.0,
            'factor_breakdown': {'market': {'regulatory_signal': {'applied_delta': 0.2}}},
        },
    }
    original_limit = ss._bucket_limit
    ss._bucket_limit = lambda _m: 2
    try:
        evicted = ss._evict_if_oversized('stocks', bucket)
    finally:
        ss._bucket_limit = original_limit
    assert evicted == 1
    # WEAK has the lowest score AND its signal is under the 0.5 threshold,
    # so it should be the one that gets evicted.
    assert 'WEAK' not in bucket, 'sub-threshold regulatory signal must NOT receive eviction protection'
    assert 'A' in bucket and 'B' in bucket
