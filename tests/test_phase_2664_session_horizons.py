"""Phase 26.64 — Overnight + Weekend calendar-gap session horizons.

Verifies the backend attaches `forward_overnight` and `forward_weekend`
blocks with the documented session-structure scaling, and that the
trading-style horizon map + frontend selector expose them.
"""
import math
from pathlib import Path

import pytest

from app.services.future_mode_service import (
    attach_forward_metrics_fast,
    TRADING_STYLE_HORIZONS,
    _SESSION_HORIZON_PARAMS,
)

APP_JS = Path(__file__).resolve().parent.parent / 'frontend' / 'app.js'
DASH_HTML = Path(__file__).resolve().parent.parent / 'frontend' / 'market-refinement-dashboard.html'


def _scored_row():
    return {
        'symbol': 'TESTX',
        'algorithm_ratings': {
            'momentum': {'score': 72.0}, 'quality': {'score': 60.0},
            'trend': {'score': 68.0}, 'stability': {'score': 55.0},
        },
        'atr_pct': 2.5,
    }


def test_session_blocks_attached():
    out = attach_forward_metrics_fast(_scored_row())
    fm = out.get('forward_metrics') or {}
    assert 'forward_overnight' in fm
    assert 'forward_weekend' in fm
    assert fm['forward_overnight'].get('session_kind') == 'overnight'
    assert fm['forward_weekend'].get('session_kind') == 'weekend'


def test_session_sigma_scaling_matches_spec():
    out = attach_forward_metrics_fast(_scored_row())
    fm = out['forward_metrics']
    daily_sigma = fm['forward_1d']['sigma_pct']
    on = fm['forward_overnight']['sigma_pct']
    we = fm['forward_weekend']['sigma_pct']
    # Overnight variance share 0.40, weekend 0.65 widened 1.15×.
    assert on == pytest.approx(daily_sigma * math.sqrt(0.40), rel=1e-3)
    assert we == pytest.approx(daily_sigma * math.sqrt(0.65) * 1.15, rel=1e-3)
    # Overnight is the calmest gap; weekend wider than overnight.
    assert on < we < daily_sigma * 1.2


def test_session_drift_weighting_matches_spec():
    out = attach_forward_metrics_fast(_scored_row())
    fm = out['forward_metrics']
    daily_drift = fm['forward_1d']['drift_pct']
    if abs(daily_drift) > 1e-9:
        assert fm['forward_overnight']['drift_pct'] == pytest.approx(0.55 * daily_drift, rel=1e-3)
        assert fm['forward_weekend']['drift_pct'] == pytest.approx(0.90 * daily_drift, rel=1e-3)


def test_session_blocks_inherit_composites():
    out = attach_forward_metrics_fast(_scored_row())
    fm = out['forward_metrics']
    for k in ('forward_overnight', 'forward_weekend'):
        # Composite fields copied from the daily template for ranking parity.
        assert 'multiscale_consistency' in fm[k]
        assert 'strategy_v2_rank_multiplier' in fm[k]


def test_trading_style_map_has_sessions():
    assert TRADING_STYLE_HORIZONS['overnight_hold']['forward_key'] == 'forward_overnight'
    assert TRADING_STYLE_HORIZONS['weekend_hold']['forward_key'] == 'forward_weekend'
    assert set(_SESSION_HORIZON_PARAMS) == {'overnight', 'weekend'}


def test_frontend_exposes_session_horizons():
    js = APP_JS.read_text(encoding='utf-8')
    assert "'overnight_hold': 'forward_overnight'" in js
    assert "'weekend_hold': 'forward_weekend'" in js
    html = DASH_HTML.read_text(encoding='utf-8')
    assert '<option value="overnight_hold">' in html
    assert '<option value="weekend_hold">' in html
