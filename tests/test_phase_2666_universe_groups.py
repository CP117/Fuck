"""Phase 26.66 — Toggleable universe groups (per-exchange shards + crypto).

Backend service + API tests.  Each test isolates the persisted active-set
file to a temp path and resets the in-memory caches so the suite never
pollutes data/active_universes.json or leaks state between tests.
"""
import math
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.services import universe_service as us

APP_JS = Path(__file__).resolve().parent.parent / 'frontend' / 'app.js'
DASH_HTML = Path(__file__).resolve().parent.parent / 'frontend' / 'market-refinement-dashboard.html'


@pytest.fixture(autouse=True)
def _isolate_active_state(tmp_path, monkeypatch):
    monkeypatch.setattr(us, 'ACTIVE_FILE', tmp_path / 'active_universes.json')
    monkeypatch.setattr(us, '_active_state_cache', None, raising=False)
    # Group/catalog caches are static across the suite; leave them warm.
    yield
    us._active_state_cache = None


def test_stock_groups_have_leveraged_and_exchange_shards():
    groups = us._stock_groups()
    keys = [g['key'] for g in groups]
    assert 'leveraged' in keys
    # At least one shard for each known exchange slug.
    for slug in ('nasdaq', 'nyse', 'nyse_arca'):
        assert any(k.startswith(slug + '_') for k in keys), f'missing shards for {slug}'
    # No shard exceeds the target chunk size.
    for g in groups:
        if g['key'] != 'leveraged':
            assert g['count'] <= us._SHARD_TARGET + 1, f'{g["key"]} too big: {g["count"]}'


def test_crypto_groups_are_core_and_rest():
    groups = us._crypto_groups()
    assert [g['key'] for g in groups] == ['crypto_core', 'crypto_rest']


def test_leveraged_variant_defaults_to_leveraged_only(monkeypatch):
    monkeypatch.setattr(us, 'is_leveraged_variant', lambda: True)
    us._active_state_cache = None
    assert us.get_active_keys('stocks') == {'leveraged'}
    assert us.get_active_keys('crypto') == set()
    assert us.is_crypto_active() is False
    # The active universe is exactly the leveraged set.
    uni = us.build_active_stock_universe()
    lev = us._stock_groups()[0]
    assert len(uni) == lev['count']


def test_full_build_defaults_to_all_groups(monkeypatch):
    monkeypatch.setattr(us, 'is_leveraged_variant', lambda: False)
    us._active_state_cache = None
    active = us.get_active_keys('stocks')
    assert active == {g['key'] for g in us._stock_groups()}
    assert us.is_crypto_active() is True


def test_toggle_changes_active_universe_size(monkeypatch):
    monkeypatch.setattr(us, 'is_leveraged_variant', lambda: True)
    us._active_state_cache = None
    base = len(us.build_active_stock_universe())          # leveraged only
    shard_key = next(g['key'] for g in us._stock_groups() if g['key'].startswith('nasdaq_'))
    us.set_group_active('stocks', shard_key, True)
    grown = len(us.build_active_stock_universe())
    assert grown > base
    us.set_group_active('stocks', shard_key, False)
    assert len(us.build_active_stock_universe()) == base


def test_toggle_rejects_unknown_key():
    res = us.set_group_active('stocks', 'does_not_exist', True)
    assert res['ok'] is False


def test_api_list_and_toggle(monkeypatch):
    from app.main import app
    client = TestClient(app)
    r = client.get('/api/universes?market=stocks')
    assert r.status_code == 200
    body = r.json()
    assert body['market'] == 'stocks'
    assert any(g['key'] == 'leveraged' for g in body['groups'])
    # Toggle a shard off via the API.
    shard = next(g['key'] for g in body['groups'] if g['key'].startswith('nyse_'))
    t = client.post('/api/universes/toggle', json={'market': 'stocks', 'key': shard, 'active': False})
    assert t.status_code == 200 and t.json()['ok'] is True
    # Crypto list works too.
    rc = client.get('/api/universes?market=crypto')
    assert rc.status_code == 200
    assert [g['key'] for g in rc.json()['groups']] == ['crypto_core', 'crypto_rest']


def test_frontend_panel_present():
    html = DASH_HTML.read_text(encoding='utf-8')
    assert 'data-testid="universes-panel"' in html
    js = APP_JS.read_text(encoding='utf-8')
    assert 'loadUniversesPanel' in js
    assert '/api/universes/toggle' in js
    assert 'wireUniversesPanel' in js
