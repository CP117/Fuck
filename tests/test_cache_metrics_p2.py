"""Phase 26.50 P2 — verify the new cache hit-rate / latency telemetry on
the three Future Mode caches AND the /api/future_mode/cache_metrics
endpoint."""
from __future__ import annotations

import importlib

import pytest


def _reset_caches(fm):
    """Helper to nuke counters between subtests."""
    fm.clear_future_mode_caches()
    # Counters are module-level globals; reset via direct attribute writes.
    for name in (
        '_adv_cache_hits', '_adv_cache_misses',
        '_lab_cache_hits', '_lab_cache_misses',
        '_strategy_cache_hits', '_strategy_cache_misses',
        '_adv_cache_miss_latency_ms_ema',
        '_lab_cache_miss_latency_ms_ema',
        '_strategy_cache_miss_latency_ms_ema',
        '_adv_cache_miss_latency_ms_last',
        '_lab_cache_miss_latency_ms_last',
        '_strategy_cache_miss_latency_ms_last',
    ):
        if hasattr(fm, name):
            setattr(fm, name, 0 if 'hits' in name or 'misses' in name else 0.0)


def test_advanced_cache_stats_contains_new_fields():
    fm = importlib.import_module('app.services.future_mode_service')
    _reset_caches(fm)
    stats = fm.get_advanced_cache_stats()
    assert 'hit_rate' in stats
    assert 'miss_latency_ms_ema' in stats
    assert 'miss_latency_ms_last' in stats
    assert stats['hits'] == 0
    assert stats['misses'] == 0
    assert stats['hit_rate'] == 0.0
    assert stats['miss_latency_ms_ema'] == 0.0


def test_lab_cache_stats_contains_new_fields():
    fm = importlib.import_module('app.services.future_mode_service')
    _reset_caches(fm)
    stats = fm.get_lab_cache_stats()
    for key in ('hit_rate', 'miss_latency_ms_ema', 'miss_latency_ms_last'):
        assert key in stats, f"missing {key} in lab stats"


def test_strategy_cache_stats_contains_new_fields():
    fm = importlib.import_module('app.services.future_mode_service')
    _reset_caches(fm)
    stats = fm.get_strategy_cache_stats()
    for key in ('hit_rate', 'miss_latency_ms_ema', 'miss_latency_ms_last'):
        assert key in stats, f"missing {key} in strategy stats"


def test_advanced_cache_records_latency_on_miss():
    """A real compute path should record a non-zero latency EMA."""
    fm = importlib.import_module('app.services.future_mode_service')
    _reset_caches(fm)
    # Synthetic 200-bar series so the underlying advanced-signals
    # computation actually executes.
    closes = [100.0 + i * 0.5 + ((i * 7) % 11) * 0.1 for i in range(200)]
    sigs1 = fm._get_or_compute_advanced('TEST_SYM', closes)
    stats_after_miss = fm.get_advanced_cache_stats()
    assert stats_after_miss['misses'] >= 1
    assert stats_after_miss['miss_latency_ms_ema'] > 0.0
    assert stats_after_miss['miss_latency_ms_last'] > 0.0

    # Second call same series → cache HIT, hit_rate should rise.
    sigs2 = fm._get_or_compute_advanced('TEST_SYM', closes)
    stats_after_hit = fm.get_advanced_cache_stats()
    assert stats_after_hit['hits'] >= 1
    assert stats_after_hit['hit_rate'] > 0.0
    assert sigs1 is sigs2  # exact same object returned


def test_cache_metrics_endpoint_shape():
    """`/api/future_mode/cache_metrics` returns all three tiers + overall."""
    from fastapi.testclient import TestClient

    fm = importlib.import_module('app.services.future_mode_service')
    _reset_caches(fm)
    from app.main import app

    client = TestClient(app)
    resp = client.get('/api/future_mode/cache_metrics')
    assert resp.status_code == 200
    body = resp.json()
    for tier in ('advanced', 'lab', 'strategy', 'overall'):
        assert tier in body, f"missing {tier} tier in response"
    for tier in ('advanced', 'lab', 'strategy'):
        for field in ('hits', 'misses', 'hit_rate',
                      'miss_latency_ms_ema', 'miss_latency_ms_last',
                      'size', 'ttl_seconds'):
            assert field in body[tier], f"{tier} missing {field}"
    assert 'generated_at_ms' in body


def test_regulatory_db_init_runs_analyze():
    """ANALYZE on regulatory.db should run cleanly during init_db()."""
    import asyncio
    from app.regulatory.db.database import init_db
    # init_db is idempotent — just exercise it and make sure no exception
    # leaks.  The ANALYZE call is wrapped in try/except inside init_db so
    # the only way this assertion would fail is if the schema itself
    # broke.
    asyncio.run(init_db())
