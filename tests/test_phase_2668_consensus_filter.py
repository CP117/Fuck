"""Phase 26.68 — 7-timeframe consensus quick-filter + sortable column.

Static integrity + Node-harness behavioural checks.
"""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
APP_JS = ROOT / 'frontend' / 'app.js'
DASH_HTML = ROOT / 'frontend' / 'market-refinement-dashboard.html'
HARNESS = ROOT / 'tests' / 'js' / 'exp_composite_harness.js'


@pytest.fixture(scope='module')
def js() -> str:
    return APP_JS.read_text(encoding='utf-8')


@pytest.fixture(scope='module')
def html() -> str:
    return DASH_HTML.read_text(encoding='utf-8')


def test_consensus_counts_and_filter_present(js):
    assert 'function _rowConsensusCounts(row)' in js
    assert 'function passesConsensusFilter(row)' in js
    assert '.filter(passesConsensusFilter)' in js
    fn = js.split('function passesConsensusFilter(row)')[1].split('\n}')[0]
    for sel in ("'up6'", "'up7'", "'down6'", "'down7'"):
        assert sel in fn


def test_consensus_sort_in_comparator(js):
    assert 'consensusSort' in js
    assert '_rowConsensusCounts(b).net - _rowConsensusCounts(a).net' in js
    keyfn = js.split('function _filterSortKey()')[1].split('\n}')[0]
    assert 'csf:' in keyfn and 'css:' in keyfn


def test_controls_and_header(html):
    assert 'data-testid="consensus-filter-row"' in html
    for sel in ('consensus-filter-up6', 'consensus-filter-up7', 'consensus-filter-down6', 'consensus-filter-down7'):
        assert f'data-testid="{sel}"' in html
    assert 'id="consensusSortHeader"' in html


def test_persistence(js):
    assert "setCookie('mrd_consensus_filter'" in js
    assert "setCookie('mrd_consensus_sort'" in js
    assert "getCookie('mrd_consensus_filter')" in js


@pytest.mark.skipif(shutil.which('node') is None, reason='node not available')
def test_consensus_filter_behaviour_via_node():
    out = subprocess.run(['node', str(HARNESS), str(APP_JS)], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, f'{out.stdout}\n{out.stderr}'
    txt = out.stdout
    assert 'ASSERT bullish net>0: true' in txt
    assert 'ASSERT up6 passes bullish: true' in txt
    assert 'ASSERT up6 rejects bearish: true' in txt
    assert 'ASSERT down7 passes bearish: true' in txt
