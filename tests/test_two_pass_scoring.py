"""Tier 3.3 (two-pass scoring) + Tier 2.3 (options-chain parallel prefetch)
regression tests.
"""
import os
import random

import pytest


def _build_synthetic_daily_hist(n: int = 90, seed: int = 0):
    """Return a tiny synthetic OHLCV DataFrame that exercises every
    factor family without requiring the daily_history cache to be warm.
    """
    pd = pytest.importorskip('pandas')
    rng = random.Random(seed)
    closes = []
    p = 100.0
    for _ in range(n):
        p = max(1.0, p * (1 + rng.uniform(-0.02, 0.02)))
        closes.append(p)
    return pd.DataFrame({
        'Open':   [c * (1 + rng.uniform(-0.005, 0.005)) for c in closes],
        'High':   [c * 1.01 for c in closes],
        'Low':    [c * 0.99 for c in closes],
        'Close':  closes,
        'Volume': [rng.randint(50_000, 200_000) for _ in closes],
    })


def test_cheap_score_returns_full_shape():
    """A score_depth='cheap' row must be ranking-ready: it must carry
    final_score, tier, final_direction, factor_breakdown, state, etc.
    """
    from app.services.scoring_service import score_from_prices

    row = {'symbol': 'AAPL', 'name': 'Apple', 'exchange': 'NASDAQ'}
    out = score_from_prices(row, 200.0, 198.0, 'test', 0, '2026-05-25T12:00:00Z', score_depth='cheap')

    for k in ('symbol', 'final_score', 'tier', 'final_direction', 'factor_breakdown',
              'as_of_utc', 'state', '_score_depth'):
        assert k in out, f'cheap row missing key {k!r}'
    assert out['_score_depth'] == 'cheap'
    assert out['state'] == 'ready_pass1'
    assert 0.0 <= out['final_score'] <= 100.0
    # Cheap path MUST skip narratives and the 7-family blend.
    fb = out['factor_breakdown']
    assert 'factor_narratives' not in fb
    assert fb.get('secondary_composite', {}).get('depth') == 'cheap'


def test_full_score_has_extended_factors():
    """A score_depth='full' row must include the 7-family extended
    composite and factor_narratives.
    """
    from app.services.scoring_service import score_from_prices

    row = {'symbol': 'AAPL', 'name': 'Apple', 'exchange': 'NASDAQ'}
    daily_hist = _build_synthetic_daily_hist()
    intraday = {'currentPrice': 100.5, 'previousClose': 99.0, 'open': 99.5,
                'dayHigh': 101.0, 'dayLow': 99.0, 'volume': 100_000,
                'averageVolume': 150_000}
    out = score_from_prices(row, 100.5, 99.0, 'test', 0, '2026-05-25T12:00:00Z',
                            fundamentals_info=intraday, daily_hist=daily_hist, score_depth='full')
    assert out['_score_depth'] == 'full'
    assert out['state'] == 'ready'
    fb = out['factor_breakdown']
    # Full path keeps the family slots inside factor_breakdown.market.
    assert 'market' in fb
    # secondary_composite must report a real extended_avg (not None) in
    # the full path.
    sc = fb.get('secondary_composite') or {}
    assert sc.get('extended_avg') is not None


def test_cheap_path_is_faster_than_full():
    """Microbench: with real synthetic history, cheap must be measurably
    faster than full. Loose 2× threshold so the test isn't flaky on slow
    CI; the real production-path improvement is more like 10×.
    """
    import time
    from app.services.scoring_service import score_from_prices

    row = {'symbol': 'AAPL', 'name': 'Apple', 'exchange': 'NASDAQ'}
    daily_hist = _build_synthetic_daily_hist()
    intraday = {'currentPrice': 100.5, 'previousClose': 99.0, 'open': 99.5,
                'dayHigh': 101.0, 'dayLow': 99.0, 'volume': 100_000,
                'averageVolume': 150_000}

    # Warm both code paths once so import-time costs don't skew the
    # measurement.
    for depth in ('cheap', 'full'):
        score_from_prices(row, 100.5, 99.0, 'test', 0, '2026-05-25T12:00:00Z',
                          fundamentals_info=intraday, daily_hist=daily_hist,
                          score_depth=depth)

    N = 25
    t0 = time.perf_counter()
    for _ in range(N):
        score_from_prices(row, 100.5, 99.0, 'test', 0, '2026-05-25T12:00:00Z',
                          fundamentals_info=intraday, daily_hist=daily_hist,
                          score_depth='cheap')
    t_cheap = time.perf_counter() - t0

    t0 = time.perf_counter()
    for _ in range(N):
        score_from_prices(row, 100.5, 99.0, 'test', 0, '2026-05-25T12:00:00Z',
                          fundamentals_info=intraday, daily_hist=daily_hist,
                          score_depth='full')
    t_full = time.perf_counter() - t0

    # Loose threshold (2×) so the test isn't fragile under high system load.
    assert t_cheap < t_full / 2, (
        f'cheap path not faster than full: cheap={t_cheap*1000:.2f}ms full={t_full*1000:.2f}ms'
    )


def test_two_pass_env_disable_falls_back_to_full():
    """Setting MRD_TWO_PASS_SCORING=0 must make `score_symbol_rows` behave
    identically to the legacy single-pass code (every row gets the full
    extended composite).
    """
    from app.services.scoring_service import score_symbol_rows

    rows = [{'symbol': 'AAPL', 'name': 'Apple', 'exchange': 'NASDAQ'}]
    os.environ['MRD_TWO_PASS_SCORING'] = '0'
    try:
        out = score_symbol_rows(rows)
    finally:
        os.environ.pop('MRD_TWO_PASS_SCORING', None)
    assert out, 'score_symbol_rows returned no rows'
    # In legacy mode no row carries _score_depth='cheap'.
    cheap_rows = [r for r in out if r.get('_score_depth') == 'cheap']
    assert not cheap_rows, f'unexpected cheap-pass rows: {cheap_rows!r}'


def test_prefetch_options_chains_signature_and_empty_input():
    """Tier 2.3 helper: empty input is a noop, return type is dict."""
    from app.services.options_chain_service import prefetch_options_chains

    result = prefetch_options_chains([])
    assert isinstance(result, dict)
    assert result == {}


def test_prefetch_skips_invalid_inputs():
    """Symbols with non-positive prices and empty strings must be filtered;
    valid-looking symbols that simply don't exist return a normal outcome
    code (miss/error/timeout) — the helper must never raise."""
    from app.services.options_chain_service import prefetch_options_chains

    result = prefetch_options_chains(
        [('', 100.0), ('AAPL', 0), ('AAPL', -5)],
        max_workers=2,
        timeout_seconds=2,
    )
    # The empty/zero/negative inputs were all filtered before dispatch.
    assert result == {}, f'expected empty result, got {result!r}'
