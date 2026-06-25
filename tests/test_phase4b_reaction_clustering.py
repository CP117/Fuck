"""
Phase 4b tests: volume sentiment + reaction-clustering engine + IOB/options
modulation.

These tests validate the contract shape and the *deterministic* behavior of the
classifier under known inputs.  Real-history shape is fabricated via pandas
DataFrames so we don't depend on network.
"""
from __future__ import annotations

import math
import pandas as pd
import pytest

from app.services.volume_sentiment import (
    compute_volume_sentiment,
    UNAVAILABLE_VOLUME_SENTIMENT,
)
from app.services.reaction_clustering_service import (
    compute_reaction_map,
    UNAVAILABLE_REACTION_MAP,
    _classify_dominant_zone,
    reset_stats,
    stats_snapshot,
)
from app.services.extended_factors import compute_extended_factors


# ---------------------------------------------------------------------------
# Synthetic OHLCV history builders
# ---------------------------------------------------------------------------

def _make_history(closes: list[float], volumes: list[float] | None = None) -> pd.DataFrame:
    """Build a minimal OHLCV DataFrame from a list of closes."""
    n = len(closes)
    volumes = volumes or [1_000_000] * n
    opens = [closes[0]] + closes[:-1]
    highs = [max(o, c) * 1.01 for o, c in zip(opens, closes)]
    lows = [min(o, c) * 0.99 for o, c in zip(opens, closes)]
    return pd.DataFrame({
        'Open': opens, 'High': highs, 'Low': lows,
        'Close': closes, 'Volume': volumes,
    })


# ---------------------------------------------------------------------------
# Volume sentiment
# ---------------------------------------------------------------------------

def test_volume_sentiment_unavailable_on_none():
    out = compute_volume_sentiment(None)
    assert out['status'] == 'unavailable'
    for key in UNAVAILABLE_VOLUME_SENTIMENT:
        assert key in out


def test_volume_sentiment_unavailable_on_empty():
    out = compute_volume_sentiment(pd.DataFrame())
    assert out['status'] == 'unavailable'


def test_volume_sentiment_bullish_history():
    # Steady uptrend with rising volume - should produce bullish read
    closes = [100 + i * 1.5 for i in range(40)]
    volumes = [1_000_000 + i * 30_000 for i in range(40)]
    df = _make_history(closes, volumes)
    out = compute_volume_sentiment(df)
    assert out['status'] == 'implemented'
    assert out['bias'] == 'bullish'
    assert out['directional_score'] > 55
    assert out['accumulation_distribution'] > 50
    assert out['bars_used'] == 40
    # buy_sell_ratio should be much larger than 1 since every bar closes up
    assert out['buy_sell_ratio'] > 4


def test_volume_sentiment_bearish_history():
    closes = [100 - i * 1.5 for i in range(40)]
    volumes = [1_000_000 + i * 30_000 for i in range(40)]
    df = _make_history(closes, volumes)
    out = compute_volume_sentiment(df)
    assert out['status'] == 'implemented'
    assert out['bias'] == 'bearish'
    assert out['directional_score'] < 45


def test_volume_sentiment_compression_regime():
    # Flat market with low volume range
    closes = [100 + (i % 2) * 0.2 for i in range(40)]
    df = _make_history(closes)
    out = compute_volume_sentiment(df)
    # The recent 5 bars have very small range; result should be compression
    # or normal (depending on smoothing) - just confirm it's never expansion here
    assert out['regime'] in ('compression', 'normal')


# ---------------------------------------------------------------------------
# Reaction clustering
# ---------------------------------------------------------------------------

def test_reaction_map_unavailable_on_insufficient_data():
    out = compute_reaction_map('AAA', 100.0, None, None)
    assert out['status'] == 'unavailable'
    out2 = compute_reaction_map('AAA', 100.0, _make_history([100, 101, 102]), None)
    # Only 3 bars - below the 12-bar floor
    assert out2['status'] == 'unavailable'


def test_reaction_map_classifies_with_pivots():
    # Create a history with clear oscillations to seed pivots
    closes = []
    for cycle in range(6):
        # Each cycle: up to 110, back to 95
        closes.extend([95, 100, 105, 110, 105, 100, 95])
    df = _make_history(closes)
    vs = compute_volume_sentiment(df)
    out = compute_reaction_map('OSCIL', 100.0, df, vs)
    assert out['status'] == 'implemented'
    assert out['classification'] in ('PROPEL', 'REJECT', 'CHOP', 'NEUTRAL')
    assert 0 <= out['propel_probability'] <= 1
    assert 0 <= out['reject_probability'] <= 1
    assert 0 <= out['chop_probability'] <= 1
    total = out['propel_probability'] + out['reject_probability'] + out['chop_probability']
    assert abs(total - 1.0) < 0.01, f'probabilities should sum to 1, got {total}'
    assert out['zone_count'] >= 1
    dz = out['dominant_zone']
    assert dz['tier'] in ('MAJOR', 'INTERMEDIATE', 'MINOR')
    assert 'evidence_score' in dz


def test_classify_dominant_zone_bullish_aligned_propels():
    """When sentiment is bullish AND we're approaching a MINOR zone from below
    AND accumulation is high, classifier should lean PROPEL."""
    zone = {
        'low': 105, 'high': 106, 'midpoint': 105.5,
        'tier': 'MINOR', 'touch_count': 1,
    }
    vs = {
        'bias': 'bullish', 'conviction_score': 80,
        'accumulation_distribution': 70,
        'effort_vs_result_label': 'efficient',
        'recent_break_bias': 'bullish', 'regime': 'expansion',
    }
    cls, p, r, c, align = _classify_dominant_zone(100.0, zone, vs)
    assert cls == 'PROPEL'
    assert p > r
    assert p > c
    assert align == 'aligned_propel'


def test_classify_dominant_zone_major_with_distribution_rejects():
    """MAJOR zone + bearish sentiment + low accumulation should REJECT."""
    zone = {
        'low': 105, 'high': 106, 'midpoint': 105.5,
        'tier': 'MAJOR', 'touch_count': 5,
    }
    vs = {
        'bias': 'bearish', 'conviction_score': 80,
        'accumulation_distribution': 30,
        'effort_vs_result_label': 'capitulating',
        'recent_break_bias': 'bearish', 'regime': 'normal',
    }
    cls, p, r, c, align = _classify_dominant_zone(100.0, zone, vs)
    assert cls == 'REJECT'
    assert r > p
    assert r > c


def test_classify_dominant_zone_absorbing_pushes_chop():
    """Absorbing effort_vs_result label should bias toward CHOP."""
    zone = {
        'low': 105, 'high': 106, 'midpoint': 105.5,
        'tier': 'INTERMEDIATE', 'touch_count': 3,
    }
    vs = {
        'bias': 'neutral', 'conviction_score': 20,
        'accumulation_distribution': 50,
        'effort_vs_result_label': 'absorbing',
        'recent_break_bias': 'neutral', 'regime': 'compression',
    }
    cls, p, r, c, align = _classify_dominant_zone(100.0, zone, vs)
    assert c > p  # chop above propel
    # When sentiment is neutral the alignment is mixed
    assert align == 'mixed'


# ---------------------------------------------------------------------------
# IOB + Options modulation through compute_extended_factors
# ---------------------------------------------------------------------------

def test_compute_extended_factors_without_daily_hist_returns_unavailable_phase4b():
    out = compute_extended_factors(
        'AAPL', last_price=150.0, prev_close=149.0,
        info={'open': 149.5, 'dayLow': 148, 'dayHigh': 151, 'volume': 1_000_000, 'averageVolume': 800_000},
        daily_hist=None,
    )
    assert out['volume_sentiment']['status'] == 'unavailable'
    assert out['reaction_map']['status'] == 'unavailable'
    # IOB still has the expected_reaction structure (fallback source)
    assert out['institutional_order_block']['expected_reaction']['source'] == 'fallback'
    assert out['institutional_order_block']['reaction_classification'] == 'NEUTRAL'
    # Options has volume_alignment field even when sentiment unavailable
    assert out['options_positioning']['volume_alignment'] == 'unavailable'
    assert 'pressure_score_adjusted' in out['options_positioning']


def test_compute_extended_factors_with_daily_hist_lights_up_phase4b():
    closes = [100 + math.sin(i / 2) * 5 for i in range(40)]
    df = _make_history(closes)
    out = compute_extended_factors(
        'AAPL', last_price=closes[-1], prev_close=closes[-2],
        info={'open': closes[-2], 'dayLow': min(closes[-5:]), 'dayHigh': max(closes[-5:]),
              'volume': 1_500_000, 'averageVolume': 1_000_000},
        daily_hist=df,
    )
    assert out['volume_sentiment']['status'] == 'implemented'
    assert out['reaction_map']['status'] == 'implemented'
    assert out['institutional_order_block']['expected_reaction']['source'] in (
        'reaction_map_inherited', 'iob_specific'
    )
    assert out['institutional_order_block']['reaction_classification'] in (
        'PROPEL', 'REJECT', 'CHOP', 'NEUTRAL'
    )
    # Options volume_alignment is one of the documented states
    assert out['options_positioning']['volume_alignment'] in (
        'aligned', 'divergent', 'mixed', 'unavailable'
    )
    assert isinstance(out['options_positioning']['pressure_score_adjusted'], (int, float))


def test_options_pressure_amplified_when_aligned():
    """When volume sentiment is strongly bullish AND options inferred score is bullish,
    pressure_score_adjusted should be >= original score."""
    # Build a strong bullish history: steady up + rising volume
    closes = [100 + i for i in range(40)]
    volumes = [1_000_000 + i * 50_000 for i in range(40)]
    df = _make_history(closes, volumes)
    out = compute_extended_factors(
        'BULL', last_price=closes[-1], prev_close=closes[-2],
        # info that pushes inferred options to bullish: large positive change pct
        info={'open': closes[-2], 'dayLow': closes[-2], 'dayHigh': closes[-1] + 1,
              'volume': 2_000_000, 'averageVolume': 1_000_000},
        daily_hist=df,
    )
    op = out['options_positioning']
    if op['volume_alignment'] == 'aligned' and op['bias'] == 'bullish':
        assert op['pressure_score_adjusted'] >= op['score']


# ---------------------------------------------------------------------------
# Status / scanner_metrics integration
# ---------------------------------------------------------------------------

def test_status_exposes_phase4b_stats():
    from fastapi.testclient import TestClient
    from app.main import app
    client = TestClient(app)
    payload = client.get('/system/status?batch=0').json()
    assert 'daily_history_stats' in payload
    assert 'reaction_clustering_stats' in payload
    for key in ('attempts', 'cache_hits', 'errors'):
        assert key in payload['daily_history_stats']
    for key in ('computed', 'classified_propel', 'classified_reject', 'classified_chop'):
        assert key in payload['reaction_clustering_stats']


def test_scanner_metrics_registry_has_phase4b_keys():
    from app.services.scanner_metrics_registry import SCANNER_METRICS
    for key in (
        'volume_sentiment_directional', 'volume_sentiment_conviction',
        'volume_sentiment_bias', 'effort_vs_result_label',
        'reaction_classification', 'reaction_propel_probability',
        'reaction_reject_probability', 'reaction_chop_probability',
        'dominant_zone_tier', 'dominant_zone_distance_pct',
        'iob_reaction_classification', 'iob_volume_alignment_score',
        'options_pressure_score_adjusted', 'options_volume_alignment',
    ):
        assert key in SCANNER_METRICS, f'scanner_metrics missing {key}'


def test_stocks_results_filter_reaction_classification():
    """Smoke: filter by reaction_classification_in should not crash even when
    most rows fall back to NEUTRAL."""
    from fastapi.testclient import TestClient
    from app.main import app
    client = TestClient(app)
    r = client.get('/stocks/results?batch=0&limit=10&reaction_classification_in=NEUTRAL,CHOP')
    assert r.status_code == 200
    rows = r.json()['results']
    for row in rows:
        assert row['scanner_metrics']['reaction_classification'] in ('NEUTRAL', 'CHOP')
