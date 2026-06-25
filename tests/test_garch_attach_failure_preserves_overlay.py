"""Phase 26.52 — GARCH overlay must not be wiped to None when a
single attach call fails (cold cache, throttled provider, etc.).

Before the fix, `attach_forward_metrics_garch` set
`row['forward_metrics_garch'] = None` whenever `len(closes) < 20`,
which blew away the last-known-good overlay the priority lane had
attached on a previous tick.  Now the function leaves the field
unchanged when an overlay already exists, so the upsert path's
preserve logic carries it forward.
"""
from __future__ import annotations


def _make_row(symbol, with_garch=False):
    row = {
        'symbol': symbol,
        'final_score': 50.0,
        'last_price': 100.0,
        'factor_breakdown': {
            'ratings': {},
            'market': {},
        },
        'forward_metrics': {
            'forward_1h': {'tier': 'fast', 'p_up_cf': 0.55, 'sigma_pct': 1.2},
        },
    }
    if with_garch:
        row['forward_metrics_garch'] = {
            'forward_1d': {'tier': 'garch', 'garch_persistence': 0.93, 'p_up_cf': 0.62},
        }
    return row


def test_attach_garch_keeps_existing_overlay_when_attach_fails():
    """If the row already has a GARCH overlay and the new attach call
    can't compute (e.g. empty closes list, no factor_scores) the
    overlay must SURVIVE — not be replaced with None.
    """
    from app.services.future_mode_service import attach_forward_metrics_garch
    row = _make_row('FAILSAFE_SYM', with_garch=True)
    # Force the failure path by stripping every factor source.  An
    # empty factor_breakdown.market means _extract_factor_scores
    # returns empty -> the function hits its early-return branch.
    row['factor_breakdown']['market'] = {}
    row['factor_breakdown']['ratings'] = {}
    # Pass a clearly-unknown symbol so the daily-history fetch yields
    # nothing -> closes stays empty -> early-return triggers.
    attach_forward_metrics_garch(row, '___NOT_A_REAL_SYMBOL_XYZ___')
    # CRITICAL: overlay must NOT be None.
    assert row.get('forward_metrics_garch') is not None, (
        'attach_forward_metrics_garch wiped the existing overlay to None on failure'
    )
    # And the original block content must be intact.
    assert row['forward_metrics_garch']['forward_1d']['garch_persistence'] == 0.93


def test_attach_garch_sets_none_when_no_prior_overlay_and_attach_fails():
    """First-time attach failure should set None (so the frontend
    correctly displays fast tier) — i.e. we only PRESERVE when there
    was something worth preserving."""
    from app.services.future_mode_service import attach_forward_metrics_garch
    row = _make_row('NEW_SYM', with_garch=False)
    row['factor_breakdown']['market'] = {}
    attach_forward_metrics_garch(row, '___NOT_A_REAL_SYMBOL_XYZ___')
    assert row.get('forward_metrics_garch') is None
