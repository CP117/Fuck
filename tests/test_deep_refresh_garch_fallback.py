"""Phase 26.50 — Regression: deep-refresh route must populate
forward_metrics_garch even when the daily-history cache was just
invalidated.

The bug: `_load_closes_cached()` uses `allow_fetch=False`, so when the
deep-refresh route invalidated the cache and the immediate fetch
afterwards happened to hit a throttle/inflight gate (returning None
without populating the cache), `attach_forward_metrics_garch` would
silently degrade to `row['forward_metrics_garch'] = None`.

The fix: deep-refresh route now does an explicit blocking
`get_daily_history(allow_fetch=True, blocking=True)` BEFORE
attaching GARCH metrics, AND `attach_forward_metrics_garch` does the
same one-shot blocking fetch fallback if its cached-closes lookup
came back too short to fit GARCH.
"""
from __future__ import annotations

import importlib


def test_attach_forward_metrics_garch_falls_back_to_blocking_fetch(monkeypatch):
    """Even when the daily-history cache is cold, GARCH attach should
    still succeed because it now performs a one-shot blocking fetch."""
    fm = importlib.import_module('app.services.future_mode_service')

    # Mock _load_closes_cached to return empty (cold cache).
    def _empty(_sym):
        return []
    monkeypatch.setattr(fm, '_load_closes_cached', _empty)

    # Mock get_daily_history(blocking=True) to return a usable DataFrame.
    import pandas as pd
    closes = [100.0 + (i % 7) * 0.5 + i * 0.05 for i in range(120)]
    df = pd.DataFrame({'Close': closes})

    def _fake_get_daily_history(sym, allow_fetch=True, blocking=False):
        assert allow_fetch is True
        assert blocking is True
        return df

    import app.services.daily_history_service as dh
    monkeypatch.setattr(dh, 'get_daily_history', _fake_get_daily_history)

    # Build a minimal row with the factor scores attach_forward_metrics_garch needs.
    row = {
        'symbol': 'TEST',
        'final_score': 50.0,
        'algorithm_ratings': {
            'momentum':  {'score': 50, 'rating': 'Available'},
            'quality':   {'score': 55, 'rating': 'Available'},
            'trend':     {'score': 60, 'rating': 'Available'},
            'stability': {'score': 45, 'rating': 'Available'},
        },
    }
    out = fm.attach_forward_metrics_garch(row, 'TEST')
    # Must not silently degrade to None — the blocking fallback must kick in.
    assert out.get('forward_metrics_garch') is not None, \
        "GARCH attach should not silently degrade when blocking fallback is available"
    assert isinstance(out['forward_metrics_garch'], dict)
    assert 'forward_1d' in out['forward_metrics_garch']
    daily_block = out['forward_metrics_garch']['forward_1d']
    assert daily_block.get('tier') == 'garch'


def test_deep_refresh_route_primes_daily_history_before_garch(monkeypatch):
    """The deep-refresh route must call get_daily_history(blocking=True)
    so that the snapshot's GARCH overlay can run on freshly-fetched data.

    We verify this by patching get_daily_history and asserting the
    blocking variant gets invoked from inside the route.
    """
    from fastapi.testclient import TestClient
    from app.main import app

    seen_blocking = []
    import pandas as pd
    df = pd.DataFrame({'Close': [100.0 + i * 0.1 for i in range(60)]})

    def _spy(sym, allow_fetch=True, blocking=False):
        seen_blocking.append({'symbol': sym, 'allow_fetch': allow_fetch, 'blocking': blocking})
        return df

    import app.services.daily_history_service as dh
    monkeypatch.setattr(dh, 'get_daily_history', _spy)
    # detail_service imports it via `from app.services.daily_history_service import get_daily_history`
    # — patch that too for the embedded fetcher.
    import app.services.detail_service as ds
    if hasattr(ds, 'get_daily_history'):
        monkeypatch.setattr(ds, 'get_daily_history', _spy)

    client = TestClient(app)
    resp = client.post('/api/future_mode/refresh/TESTSYM?market=stocks')
    # Route may legitimately 404 if the symbol resolves to no row — but the
    # blocking-fetch call should already have been issued before the 404.
    assert resp.status_code in (200, 404)
    blocking_calls = [c for c in seen_blocking if c['blocking'] is True]
    assert blocking_calls, (
        "Deep-refresh route did not perform a blocking daily-history fetch. "
        f"Calls observed: {seen_blocking}"
    )
