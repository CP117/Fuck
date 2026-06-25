"""Tier 26.18.c — resilient_get behavioural tests.

These are pure-Python unit tests (no network) that monkey-patch
`requests.get` / `httpx.get` to assert the retry / backoff / Retry-After
behaviour of the shared HTTP helper.
"""
from __future__ import annotations

import time
from unittest.mock import MagicMock, patch

import pytest

from app.services.http_client import (
    DEFAULT_GET,
    ResilientGetConfig,
    ResilientResponse,
    random_user_agent,
    resilient_get,
    _RETRYABLE_STATUS,
)


def test_random_user_agent_returns_real_ua_string():
    ua = random_user_agent()
    assert isinstance(ua, str) and len(ua) > 20
    assert 'Mozilla' in ua or 'AppleWebKit' in ua


def test_2xx_response_returns_on_first_attempt():
    """Happy path: 200 OK ends after 1 attempt, no retries."""
    fake = MagicMock()
    fake.status_code = 200
    fake.text = '{"ok": true}'
    fake.headers = {'Content-Type': 'application/json'}
    with patch('app.services.http_client.requests.get', return_value=fake) as m:
        r = resilient_get('https://example.com/x')
    assert r.status_code == 200
    assert r.attempts == 1
    assert r.error is None
    assert r.ok
    assert m.call_count == 1


def test_404_does_not_retry():
    """Permanent 4xx: no retry, returns on first attempt."""
    fake = MagicMock()
    fake.status_code = 404
    fake.text = 'not found'
    fake.headers = {}
    with patch('app.services.http_client.requests.get', return_value=fake) as m:
        r = resilient_get('https://example.com/missing')
    assert r.status_code == 404
    assert r.attempts == 1
    assert not r.ok
    assert m.call_count == 1


def test_503_retries_until_success():
    """Transient 503 followed by 200: exactly N attempts, returns 200."""
    responses = []
    for status in (503, 503, 200):
        m = MagicMock()
        m.status_code = status
        m.text = 'ok' if status == 200 else 'temporary'
        m.headers = {}
        responses.append(m)
    cfg = ResilientGetConfig(max_attempts=3, backoff_initial=0.001,
                             backoff_cap=0.01, jitter_max=0.0)
    with patch('app.services.http_client.requests.get', side_effect=responses) as m_get:
        r = resilient_get('https://example.com/flaky', cfg=cfg)
    assert r.status_code == 200
    assert r.attempts == 3
    assert m_get.call_count == 3


def test_503_exhausts_retries_returns_last_status():
    """All retries fail with 503: returns the last 503 status."""
    fake = MagicMock()
    fake.status_code = 503
    fake.text = 'still down'
    fake.headers = {}
    cfg = ResilientGetConfig(max_attempts=3, backoff_initial=0.001,
                             backoff_cap=0.01, jitter_max=0.0)
    with patch('app.services.http_client.requests.get', return_value=fake) as m_get:
        r = resilient_get('https://example.com/down', cfg=cfg)
    assert r.status_code == 503
    assert r.attempts == 3
    assert m_get.call_count == 3
    assert r.error == 'http_503'


def test_retry_after_header_is_honored_and_capped():
    """Server says Retry-After: 60. Our cap is 1s. We should sleep <=1s + jitter."""
    seq = [MagicMock(), MagicMock()]
    seq[0].status_code = 429
    seq[0].text = 'slow down'
    seq[0].headers = {'Retry-After': '60'}  # 60s would block forever
    seq[1].status_code = 200
    seq[1].text = 'ok'
    seq[1].headers = {}
    cfg = ResilientGetConfig(
        max_attempts=2, backoff_initial=0.5, backoff_cap=2.0,
        jitter_max=0.0, retry_after_cap_seconds=0.05,  # cap to 50ms
    )
    t0 = time.perf_counter()
    with patch('app.services.http_client.requests.get', side_effect=seq):
        r = resilient_get('https://example.com/rl', cfg=cfg)
    elapsed = time.perf_counter() - t0
    assert r.status_code == 200
    assert r.attempts == 2
    # Should be well under 1s even though server said 60s.
    assert elapsed < 0.5, f'retry-after cap not honored, elapsed={elapsed:.2f}s'


def test_connection_error_retries_then_succeeds():
    """ConnectionError, ConnectionError, 200: retried 3 times, returns 200."""
    import requests as _r
    ok = MagicMock()
    ok.status_code = 200
    ok.text = 'ok'
    ok.headers = {}
    seq = [
        _r.exceptions.ConnectionError('reset'),
        _r.exceptions.ConnectionError('reset'),
        ok,
    ]
    cfg = ResilientGetConfig(max_attempts=3, backoff_initial=0.001,
                             backoff_cap=0.005, jitter_max=0.0)
    with patch('app.services.http_client.requests.get', side_effect=seq) as m:
        r = resilient_get('https://example.com/jittery', cfg=cfg)
    assert r.status_code == 200
    assert r.attempts == 3
    assert m.call_count == 3


def test_connection_error_exhausts_and_returns_zero_status():
    """All retries fail with ConnectionError -> status_code == 0, error set."""
    import requests as _r
    cfg = ResilientGetConfig(max_attempts=2, backoff_initial=0.001,
                             backoff_cap=0.005, jitter_max=0.0)
    with patch('app.services.http_client.requests.get',
               side_effect=_r.exceptions.ConnectionError('reset')) as m:
        r = resilient_get('https://example.com/dead', cfg=cfg)
    assert r.status_code == 0
    assert r.attempts == 2
    assert r.error and 'ConnectionError' in r.error
    assert m.call_count == 2


def test_unexpected_exception_is_not_retried():
    """Programmer-error exceptions (TypeError) should NOT be retried."""
    cfg = ResilientGetConfig(max_attempts=5, backoff_initial=0.001)
    with patch('app.services.http_client.requests.get',
               side_effect=TypeError('bad call')) as m:
        r = resilient_get('https://example.com/x', cfg=cfg)
    assert r.status_code == 0
    assert r.attempts == 1, 'unexpected exceptions must not retry'
    assert m.call_count == 1
    assert r.error and 'TypeError' in r.error


def test_user_agent_rotates_on_retry():
    """Each retry should advertise a (possibly) different UA from the pool."""
    seq = [MagicMock(), MagicMock(), MagicMock()]
    for m in seq:
        m.status_code = 503
        m.text = 'down'
        m.headers = {}
    cfg = ResilientGetConfig(max_attempts=3, backoff_initial=0.001,
                             backoff_cap=0.005, jitter_max=0.0)
    captured_uas = []
    def _spy(url, params=None, headers=None, timeout=None):
        captured_uas.append((headers or {}).get('User-Agent', ''))
        return seq[len(captured_uas) - 1]
    with patch('app.services.http_client.requests.get', side_effect=_spy):
        resilient_get('https://example.com/x', cfg=cfg, rotate_ua=True)
    # All 3 calls saw a UA header populated.
    assert all(ua for ua in captured_uas)
    # All UAs were from our pool (Mozilla/... format).
    assert all('Mozilla' in ua for ua in captured_uas)


def test_resilient_response_json_method():
    """ResilientResponse.json() should parse the .text body."""
    r = ResilientResponse(status_code=200, text='{"a": 1, "b": 2}',
                          headers={}, url='x', attempts=1)
    assert r.json() == {'a': 1, 'b': 2}


def test_retryable_status_set_contains_expected_codes():
    """Sanity check: 429 / 5xx are retryable; 200/404/401 are NOT."""
    for code in (408, 425, 429, 500, 502, 503, 504):
        assert code in _RETRYABLE_STATUS, f'{code} should be retryable'
    for code in (200, 201, 204, 301, 304, 400, 401, 403, 404, 410):
        assert code not in _RETRYABLE_STATUS, f'{code} should NOT be retryable'


def test_resilient_get_empty_url_raises():
    """Programmer-error guard."""
    with pytest.raises(ValueError):
        resilient_get('')
