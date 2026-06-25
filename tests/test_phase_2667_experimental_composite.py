"""Phase 26.67 — Experimental all-metrics composite forecast.

Static integrity checks PLUS a real execution test: a headless Node harness
loads app.js with DOM stubs and runs `_experimentalComposite` on synthetic
bullish/bearish payloads, asserting the directional + confidence behaviour.
The Node test is skipped gracefully if `node` is unavailable.
"""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
APP_JS = ROOT / 'frontend' / 'app.js'
HARNESS = ROOT / 'tests' / 'js' / 'exp_composite_harness.js'


@pytest.fixture(scope='module')
def js() -> str:
    return APP_JS.read_text(encoding='utf-8')


def test_engine_and_card_present(js):
    assert 'function _experimentalComposite(detail, tf)' in js
    assert 'function renderExperimentalCompositeCard(detail)' in js
    assert 'data-testid="exp-composite-card"' in js
    assert 'EXPERIMENTAL' in js


def test_seven_timeframes(js):
    block = js.split('const _EXP_TIMEFRAMES = [')[1].split('];')[0]
    for key in ("'15m'", "'1h'", "'4h'", "'10h'", "'overnight'", "'week'", "'month'"):
        assert key in block, f'missing timeframe {key}'


def test_card_wired_into_detail_and_clicks(js):
    assert '${renderExperimentalCompositeCard(detail)}' in js
    assert "document.body.addEventListener('click', _expCompositeClick)" in js


def test_leaderboard_consensus_strip(js):
    # Per-row 7-timeframe consensus strip + its leaderboard column cell.
    assert 'function _rowConsensusStrip(row)' in js
    assert '_rowConsensusStrip(row)' in js
    assert 'col-fm col-consensus' in js
    # Memoised on the row to survive the live-tick re-renders.
    assert 'row.__csSig' in js


def test_consensus_column_header_present():
    html = (ROOT / 'frontend' / 'market-refinement-dashboard.html').read_text(encoding='utf-8')
    assert 'col-consensus' in html
    assert '7-TF' in html


def test_intensity_weighting_used(js):
    # The composite must weight by metric conviction (intensity) via _ffDirVote
    # and modulate confidence via _ffQualityVote — not a flat majority vote.
    fn = js.split('function _experimentalComposite(detail, tf)')[1].split('\nfunction ')[0]
    assert '_ffDirVote(' in fn
    assert '_ffQualityVote(' in fn
    assert '_expAffinity(' in fn
    assert 'Math.tanh(' in fn


@pytest.mark.skipif(shutil.which('node') is None, reason='node not available')
def test_composite_behaviour_via_node():
    out = subprocess.run(
        ['node', str(HARNESS), str(APP_JS)],
        capture_output=True, text=True, timeout=60,
    )
    assert out.returncode == 0, f'harness failed:\n{out.stdout}\n{out.stderr}'
    txt = out.stdout
    assert 'ASSERT allUp(bullish): true' in txt
    assert 'ASSERT month_conf>=15m_conf: true' in txt
    assert 'ASSERT card renders 7 buttons: true' in txt
    assert 'ASSERT row strip has 7 cells: true' in txt
    assert 'ASSERT row strip cached: true' in txt
    # Bearish payload must produce Down calls.
    assert '-> Down' in txt
