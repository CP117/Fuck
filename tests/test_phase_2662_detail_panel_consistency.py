"""Phase 26.62 — Detail-panel reading consistency + live-tick continuity.

These are *frontend integrity* assertions (the dashboard is Vanilla JS, so
we guard the critical invariants by inspecting app.js rather than driving a
browser).  They lock in the two bug fixes the user reported:

  1.  Metric cells must be colored by their OWN live-reading tone — NOT by
      the row's shared blended-direction class — so a 63% (bullish) P(up)
      cell can never be painted red while its popover badge says Bullish.

  2.  The Future Forecast card must survive a 2-second live-tick that lands
      on a transient snapshot row missing the forward bundle (it must reuse
      the last-good bundle instead of blanking out).
"""
from pathlib import Path

import pytest

APP_JS = Path(__file__).resolve().parent.parent / 'frontend' / 'app.js'
STYLES = Path(__file__).resolve().parent.parent / 'frontend' / 'styles.css'


@pytest.fixture(scope='module')
def js() -> str:
    return APP_JS.read_text(encoding='utf-8')


@pytest.fixture(scope='module')
def css() -> str:
    return STYLES.read_text(encoding='utf-8')


def test_cell_color_helper_exists(js):
    assert 'function _ffToneClass(tone)' in js
    assert 'function _ffCellColor(metricId, value)' in js
    # The helper must drive the cell color off the live reading.
    assert '_ffToneClass(_ffLiveReading(metricId, value).tone)' in js


def test_live_reading_accepts_explicit_value(js):
    # The popover badge and the cell color must share ONE logic path.
    assert 'function _ffLiveReading(metricId, explicitValue)' in js
    assert '(explicitValue !== undefined) ? explicitValue' in js


def test_direction_cf_cell_shows_raw_value(js):
    # Direction CF cell must surface the RAW CF direction (rawDirCf) so it
    # agrees with its own popover badge, not the blended overall direction.
    assert "_ffCellWrap('direction_cf', `<span class=\"ff-label\">Direction CF</span><span class=\"ff-value ${_ffCellColor('direction_cf', rawDirCf)}\">${esc(rawDirCf)}" in js


def test_p_up_cf_cell_not_painted_by_shared_dirclass(js):
    # The exact old buggy fragment (P(up) CF colored by ${dirClass}) must be gone.
    assert '<span class="ff-label">P(up) CF</span><span class="ff-value ${dirClass}">' not in js
    # And it must now color by its own reading.
    assert "_ffCellColor('p_up_cf', pUpCf)" in js


def test_live_tick_continuity_cache(js):
    assert 'state._lastGoodForecast' in js
    assert '_liveHasBundle' in js
    # Cache is reset when the user switches symbols.
    assert "state._lastGoodForecast = null;" in js


def test_css_has_tone_value_classes(css):
    for cls in ('.ff-value.caution', '.ff-value.neutral', '.ff-value.info'):
        assert cls in css, f'missing CSS for {cls}'
