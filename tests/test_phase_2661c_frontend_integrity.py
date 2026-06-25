"""Phase 26.61c — frontend integrity tests.

These tests ensure the leaderboard column shells, the Unlocked
Experimental Mode toggle, the diff-counter badge, and the metrics-hub
scrolling fix are all present in the SHIPPED files.  They're cheap
'string-grep' integration tests — they prevent silent file
corruption between iterations of the leveraged ZIP.
"""
from __future__ import annotations

from pathlib import Path


_FRONTEND = Path(__file__).resolve().parent.parent / 'frontend'


def _read(name: str) -> str:
    return (_FRONTEND / name).read_text(encoding='utf-8')


# ---------------------------------------------------------------------------
# 1) Per-blend leaderboard columns
# ---------------------------------------------------------------------------
def test_dashboard_html_has_all_7_blend_columns():
    html = _read('market-refinement-dashboard.html')
    # Every <th data-blend="..."> must be present
    for blend in ('lab', 'strategy', 'strategy_v2', 'regime_risk',
                  'liq_kelly', 'ml', 'reality_breaker'):
        marker = f'data-blend="{blend}"'
        assert marker in html, f'missing blend column header for {blend}'


def test_app_js_renders_blend_cells_in_rows():
    js = _read('app.js')
    # renderBlendCells must reference each of the 7 multiplier keys
    for key in ('lab_rank_multiplier', 'strategy_rank_multiplier',
                'strategy_v2_rank_multiplier', 'regime_risk_multiplier',
                'liq_kelly_factor', 'ml_rank_multiplier',
                'reality_breaker_multiplier'):
        assert key in js, f'app.js never references {key}'


def test_app_js_syncs_blend_column_visibility():
    js = _read('app.js')
    assert '_syncBlendColumnVisibility' in js
    # Each blend state must be checked in the sync helper
    assert 'blendStrategyV2IntoRanking' in js
    assert 'blendRegimeRiskIntoRanking' in js
    assert 'blendMlOverlayIntoRanking' in js
    assert 'blendRealityBreakerIntoRanking' in js


# ---------------------------------------------------------------------------
# 2) Unlocked Experimental Mode
# ---------------------------------------------------------------------------
def test_unlocked_toggle_in_html_and_state():
    html = _read('market-refinement-dashboard.html')
    js = _read('app.js')
    assert 'advancedExperimentalUnlocked' in html
    assert 'data-testid="advanced-experimental-unlocked"' in html
    assert 'NO GUARDRAILS' in html
    assert 'advancedExperimentalUnlocked: false' in js, \
        'Unlocked mode must DEFAULT OFF in state'
    # Cookie persistence
    assert 'mrd_adv_exp_unlocked' in js


def test_unlocked_mode_disabled_when_master_off():
    """Restoring from cookies must force unlocked=false when master is off."""
    js = _read('app.js')
    # The restore-from-cookie path
    assert 'state.advancedExperimentalUnlocked = false' in js


def test_unlocked_mode_squares_reality_breaker_multiplier():
    """Unlocked mode applies Math.pow(rbMult, 2) in the rank pipeline."""
    js = _read('app.js')
    assert 'Math.pow(rbMult, 2)' in js


def test_unlocked_mode_bypasses_deadband():
    """Direction blending uses 1.0±ε thresholds when unlocked, 5% guarded."""
    js = _read('app.js')
    assert 'const unlocked = !!(state.advancedExperimentalMode && state.advancedExperimentalUnlocked)' in js
    assert 'REINFORCE_THRESHOLD = unlocked ?' in js
    assert 'DAMPEN_THRESHOLD = unlocked ?' in js


def test_unlocked_mode_can_flip_direction():
    """Bullish + dampen with unlocked must flip to Bearish (not Neutral)."""
    js = _read('app.js')
    assert "dir = unlocked ? 'Bearish' : 'Neutral'" in js
    assert "dir = unlocked ? 'Bullish' : 'Neutral'" in js


# ---------------------------------------------------------------------------
# 3) Metrics Hub scrolling fix
# ---------------------------------------------------------------------------
def test_metrics_hub_css_overrides_overflow_hidden():
    css = _read('metrics-hub.css')
    # styles.css ships `body{overflow:hidden}` for the dashboard layout.
    # The hub MUST override it.
    assert 'overflow: auto !important' in css
    assert 'metrics-hub-body' in css
    assert 'height: auto !important' in css


# ---------------------------------------------------------------------------
# 4) Diff vs defaults badge
# ---------------------------------------------------------------------------
def test_diff_badge_html_and_logic():
    html = _read('metrics-hub.html')
    js = _read('metrics-hub.js')
    css = _read('metrics-hub.css')
    assert 'id="mhDiffBadge"' in html
    assert 'data-testid="diff-badge"' in html
    assert '_countDiffs' in js
    assert 'renderDiffBadge' in js
    # CSS class for the dirty state
    assert '.mh-diff-badge.is-dirty' in css
