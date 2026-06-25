"""Phase 26.63 — Predictive overall summary + unified blended forecast.

Frontend-integrity assertions guarding:
  1. A Predictive Expansion (26.60) "Overall Predictive prediction" summary
     exists, mirroring the Lab + Strategy summaries.
  2. A conviction-weighted blended-forecast engine fuses EVERY active
     section (base CF core + Lab + Strategy + Predictive + Reality Breakers)
     into the top-of-cell "Overall blended forecast" banner.
"""
from pathlib import Path

import pytest

APP_JS = Path(__file__).resolve().parent.parent / 'frontend' / 'app.js'


@pytest.fixture(scope='module')
def js() -> str:
    return APP_JS.read_text(encoding='utf-8')


def test_blended_forecast_engine_exists(js):
    assert 'function _ffBlendedForecast(' in js
    assert 'function _ffDirVote(' in js
    assert 'function _ffQualityVote(' in js
    assert 'Math.tanh(' in js  # bounded consensus


def test_blended_forecast_consumes_all_sections(js):
    eng = js.split('function _ffBlendedForecast(')[1].split('\n}')[0]
    # Base CF core anchors
    for token in ('direction_cf', 'p_up_cf', 'effective_kelly_rank'):
        assert token in eng
    # Lab directional signals
    assert 'ssa_trend_slope_pct_per_day' in eng
    # Strategy directional signals
    assert 'strategy_emd_slope_pct' in eng
    # Predictive 26.60 directional signals
    for token in ('msm_drift_premium', 'trend_curvature_pct', 'multiscale_consistency', 'ml_residual_edge'):
        assert token in eng
    # Reality breakers (gated by advanced experimental mode)
    assert 'local_causal_cone_signal' in eng
    assert 'quantum_path_interference_index' in eng


def test_predictive_summary_exists(js):
    assert 'renderPredictiveSummary' in js
    assert 'Overall Predictive prediction' in js
    # Wired into the predictive section render.
    assert '${renderPredictiveSummary()}' in js


def test_overall_banner_no_longer_gated_on_lab_strategy_only(js):
    # The old banner only showed when (labActive || stratActive); the new
    # one shows whenever a forecast tier exists and uses the blend engine.
    assert 'const bf = _ffBlendedForecast(blk, lab, strategy, predictive);' in js
    assert 'data-testid="ff-overall-banner"' in js
