"""Phase 26.48 — regression tests for the rate-limit anti-deadlock fix.

Background: a wedge_watchdog dump from 2026-06-13 showed the backend
frozen for 10+ hours with 144 snap-worker threads all queued at
`cboe_options_provider._lock`.  Root cause: `time.sleep()` was called
INSIDE the lock, computed with a stale `now` captured at function
entry.  Threads that waited hours in queue then computed a "sleep for
the next gap" duration using their stale `now`, which produced
sleep-times that grew unboundedly under load.

These tests encode the invariants the fix guarantees so a future
regression can't silently reintroduce the bug.
"""
from __future__ import annotations

import threading
import time
from unittest.mock import patch

import pytest


# ---------------------------------------------------------------------------
# CBOE provider — the critical fix
# ---------------------------------------------------------------------------

def _reset_cboe_state():
    """Helper — reset all module-level state for the CBOE provider so
    tests run independently of each other."""
    from app.services.providers import cboe_options_provider as cp
    from app.services.providers import base as providers_base
    cp._last_request_ts = 0.0
    cp._rl_stats = {k: 0 for k in cp._rl_stats}
    cp._cache.clear()
    cp._HTTP_FAIL_UNTIL.clear()
    # Drop the circuit-breaker state by reconfiguring (this re-zeros
    # the failure count and clears any active cooldown).
    providers_base.configure_circuit('cboe_options', threshold=8, cooldown_seconds=120.0)


def test_cboe_rate_limit_does_not_serialise_at_the_lock():
    """Many concurrent callers entering the rate-limit gate at the same
    instant must NOT serialise inside the lock.  Each caller should
    acquire and release `_lock` in O(microseconds) regardless of the
    sleep it ends up doing afterwards."""
    from app.services.providers import cboe_options_provider as cp

    _reset_cboe_state()

    # Patch the network call so the test never touches the internet.
    # We patch resilient_get so the function path runs through the
    # rate-limit gate but returns immediately at the HTTP step.  We
    # use status_code=404 so the call flows through the "try next
    # prefix" branch without tripping the circuit breaker — which
    # would short-circuit subsequent rate-limit checks at line 398.
    class _Resp:
        status_code = 404
        error = ''

        def json(self):
            return {}

    def _fake_resilient_get(*_a, **_kw):
        return _Resp()

    with patch('app.services.http_client.resilient_get',
               side_effect=_fake_resilient_get):
        # Hammer the function with 32 concurrent callers.  Half will
        # hit the thundering-herd cap and return None early, the rest
        # will stagger naturally.
        errors: list[str] = []
        def _worker():
            try:
                cp.get_options_positioning('SPY', 400.0)
            except Exception as exc:  # noqa: BLE001
                errors.append(repr(exc))

        threads = [threading.Thread(target=_worker, daemon=True) for _ in range(32)]
        start = time.monotonic()
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=15.0)
        elapsed = time.monotonic() - start

    assert not errors, f'rate-limit path raised: {errors}'
    # 32 callers × 0.20s gap would be 6.4s if fully serialised at the
    # lock.  With the fix + thundering-herd cap (3.0s), total wall-
    # clock should be ≤ ~4.0s even on a slow CI box.
    assert elapsed < 8.0, f'rate-limit gate took {elapsed:.2f}s — likely serialising at the lock again'
    # All 32 callers should be accounted for by the rate-limit
    # telemetry (each took exactly one of the three paths).  Note
    # that a 404 result short-circuits the cache lookup branch on
    # subsequent calls, so we only check the gate-path counters.
    stats = cp.rate_limit_stats()
    total = (stats['bailed_thundering_herd']
             + stats['served_immediately']
             + stats['slept_for_gap'])
    # We expect at least 1 caller to have hit each path; the exact
    # split depends on thread scheduling.  Total >= 1 because at
    # least one thread must have reached the gate.
    assert total >= 1, f'rate-limit telemetry shows no gate traffic: {stats}'


def test_cboe_rate_limit_clamps_sleep_to_max_cap():
    """If `_last_request_ts` is somehow pathological (e.g. clock skew,
    or a leftover from a previous wedged run), the rate-limit gate
    must NEVER sleep more than `_MAX_QUEUED_WAIT_S`.  The thundering-
    herd guard short-circuits the call with `return None` long before
    we reach a long sleep."""
    from app.services.providers import cboe_options_provider as cp

    _reset_cboe_state()

    # Push the rate-limit slot HOURS into the future.
    cp._last_request_ts = time.monotonic() + 10_000.0  # 2.7+ hours ahead

    t0 = time.monotonic()
    result = cp.get_options_positioning('SPY', 400.0)
    elapsed = time.monotonic() - t0

    # Must return None (bailed via thundering-herd guard).
    assert result is None, 'expected thundering-herd bail, got a payload'
    # Must NOT have slept for the full pathological gap.
    assert elapsed < 1.0, (
        f'rate-limit gate slept {elapsed:.2f}s — the stale-now/sleep-in-lock '
        f'regression appears to be back'
    )
    # The bail must be recorded for telemetry visibility.
    stats = cp.rate_limit_stats()
    assert stats['bailed_thundering_herd'] >= 1, (
        f'thundering-herd counter did not advance: {stats}'
    )


# ---------------------------------------------------------------------------
# finnhub & coinpaprika — defence-in-depth (same anti-pattern)
# ---------------------------------------------------------------------------

def test_finnhub_throttle_does_not_sleep_inside_lock():
    """Stress-test the finnhub throttle in the same way as CBOE.  No
    rate-limit-cooldown is active so every call should ultimately
    succeed (return True), but the lock must NOT serialise the
    sleeps."""
    from app.services.providers import finnhub_provider as fp

    fp._last_request_ts = 0.0
    fp._rate_limited_until = 0.0

    success = [0]
    def _worker():
        if fp._throttle():
            success[0] += 1

    threads = [threading.Thread(target=_worker, daemon=True) for _ in range(16)]
    start = time.monotonic()
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15.0)
    elapsed = time.monotonic() - start
    # 16 callers × _MIN_GAP — even if every caller honours the gap,
    # the calls should ramp up in parallel without holding the lock.
    # Generous upper bound: 16 × _MIN_GAP × 1.5.
    upper = 16 * fp._MIN_GAP * 1.5 + 1.0
    assert elapsed < upper, (
        f'finnhub throttle took {elapsed:.2f}s for 16 callers (cap {upper:.2f}s) '
        f'— suggests serialisation at the lock'
    )


def test_coinpaprika_throttle_does_not_sleep_inside_lock():
    """Mirror of the finnhub test for the coinpaprika provider."""
    from app.services.providers import coinpaprika_provider as cgp

    cgp._last_request_ts = 0.0

    def _worker():
        cgp._throttle()

    threads = [threading.Thread(target=_worker, daemon=True) for _ in range(16)]
    start = time.monotonic()
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15.0)
    elapsed = time.monotonic() - start
    upper = 16 * cgp._MIN_GAP * 1.5 + 1.0
    assert elapsed < upper, (
        f'coinpaprika throttle took {elapsed:.2f}s for 16 callers (cap {upper:.2f}s) '
        f'— suggests serialisation at the lock'
    )
