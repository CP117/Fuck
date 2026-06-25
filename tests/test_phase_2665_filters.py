"""Phase 26.65 — Bull×Bull priority sort + Reality-Breaker rating filter.

Frontend-integrity assertions (Vanilla JS dashboard).
"""
from pathlib import Path

import pytest

APP_JS = Path(__file__).resolve().parent.parent / 'frontend' / 'app.js'
DASH_HTML = Path(__file__).resolve().parent.parent / 'frontend' / 'market-refinement-dashboard.html'


@pytest.fixture(scope='module')
def js() -> str:
    return APP_JS.read_text(encoding='utf-8')


@pytest.fixture(scope='module')
def html() -> str:
    return DASH_HTML.read_text(encoding='utf-8')


def test_bull_bull_state_and_logic(js):
    assert 'bullBullPriority' in js
    assert 'function bullBullPriorityBit(row)' in js
    # Both classical Direction and forward F-DIR must be Bullish.
    fn = js.split('function bullBullPriorityBit(row)')[1].split('\n}')[0]
    assert "row.final_direction" in fn
    assert "effectiveFutureDirection(fm).dir" in fn
    # Used as the primary sort key.
    assert 'bullBullPriorityBit(b) - bullBullPriorityBit(a)' in js


def test_rb_filter_logic(js):
    assert 'function passesRealityBreakerFilter(row)' in js
    fn = js.split('function passesRealityBreakerFilter(row)')[1].split('\n}')[0]
    assert 'reality_breaker_multiplier' in fn
    assert "sel === 'endorse'" in fn and "sel === 'caution'" in fn and "sel === 'neutral'" in fn
    # Only active under Advanced Experimental Mode.
    assert 'state.advancedExperimentalMode' in fn
    # Wired into the filter pipeline.
    assert '.filter(passesRealityBreakerFilter)' in js


def test_cache_key_includes_new_filters(js):
    keyfn = js.split('function _filterSortKey()')[1].split('\n}')[0]
    assert 'bb:' in keyfn
    assert 'rbf:' in keyfn


def test_controls_present_in_html(html):
    assert 'data-testid="bull-bull-priority-btn"' in html
    assert 'data-testid="rb-filter-row"' in html
    for sel in ('rb-filter-all', 'rb-filter-endorse', 'rb-filter-neutral', 'rb-filter-caution'):
        assert f'data-testid="{sel}"' in html


def test_persistence_wired(js):
    assert "setCookie('mrd_bull_bull_priority'" in js
    assert "setCookie('mrd_rb_filter'" in js
    assert "getCookie('mrd_bull_bull_priority')" in js
