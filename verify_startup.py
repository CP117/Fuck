"""
Hardened startup verification.

Per Doc 1 \u00a7"hard lessons", smoke imports + universe load were NOT enough to
prevent /stocks/results from failing immediately at runtime.  This verifier
must call REAL routes through the FastAPI test client and assert every
required contract field is present on every returned row.

Run before declaring the backend ready.  Returns non-zero exit code on any
contract failure.
"""
from __future__ import annotations

import sys

from fastapi.testclient import TestClient


REQUIRED_ROW_KEYS = (
    'symbol', 'name', 'exchange', 'final_score', 'tier', 'final_direction',
    'resolution_label', 'factor_breakdown', 'as_of_utc', 'age_seconds',
    'freshness_label', 'stale', 'data_source', 'preview_only', 'state',
)

REQUIRED_FACTOR_FAMILIES = (
    'trend_volume_delta', 'institutional_confluence', 'options_positioning',
    'institutional_order_block', 'dark_pool_proxy',
)


def _fail(msg: str) -> None:
    print(f'[verify_startup] FAIL: {msg}', file=sys.stderr)
    sys.exit(1)


def main() -> None:
    print('[verify_startup] importing app...')
    try:
        from app.main import app
    except Exception as exc:  # noqa: BLE001
        _fail(f'app import failed: {exc}')
        return

    print('[verify_startup] loading universe...')
    try:
        from app.services.universe_service import get_universe
        universe = get_universe('stocks')
        if len(universe) < 100:
            _fail(f'universe seems empty: {len(universe)} symbols')
        print(f'[verify_startup] universe loaded: {len(universe)} symbols (first: {universe[0].get("symbol") if universe else "<none>"})')
    except Exception as exc:  # noqa: BLE001
        _fail(f'universe load failed: {exc}')
        return

    client = TestClient(app)

    print('[verify_startup] GET /healthz')
    r = client.get('/healthz')
    if r.status_code != 200:
        _fail(f'/healthz returned {r.status_code}')

    print('[verify_startup] GET /system/status?batch=0')
    r = client.get('/system/status?batch=0')
    if r.status_code != 200:
        _fail(f'/system/status returned {r.status_code}')
    status_payload = r.json()
    for key in ('backend_ok', 'provider', 'cache', 'warmer', 'defaulted_fields',
                'last_known_good', 'failure_classes'):
        if key not in status_payload:
            _fail(f'/system/status missing key {key}')

    print('[verify_startup] GET /stocks/results?batch=0&limit=25')
    r = client.get('/stocks/results?batch=0&limit=25&preset=all')
    if r.status_code != 200:
        _fail(f'/stocks/results returned {r.status_code}: {r.text[:200]}')
    results_payload = r.json()
    rows = results_payload.get('results') or []
    if not rows:
        _fail('/stocks/results returned an empty results list')
    print(f'[verify_startup] /stocks/results returned {len(rows)} rows')

    for idx, row in enumerate(rows):
        for key in REQUIRED_ROW_KEYS:
            if key not in row:
                _fail(f'row #{idx} ({row.get("symbol")}) missing required key {key}')
        market = (row.get('factor_breakdown') or {}).get('market') or {}
        for family in REQUIRED_FACTOR_FAMILIES:
            if family not in market:
                _fail(f'row #{idx} ({row.get("symbol")}) missing factor family {family}')
        # The previously-fatal field
        opt = market.get('options_positioning') or {}
        if 'gamma_level_label' not in opt:
            _fail(f'row #{idx} ({row.get("symbol")}) options_positioning missing gamma_level_label')
        if not isinstance(opt['gamma_level_label'], str):
            _fail(f'row #{idx} gamma_level_label is not a string: {type(opt["gamma_level_label"])}')

    print('[verify_startup] GET /search?q=AA')
    if client.get('/search?q=AA').status_code != 200:
        _fail('/search returned non-200')
    print('[verify_startup] GET /search/symbols?q=AA')
    if client.get('/search/symbols?q=AA').status_code != 200:
        _fail('/search/symbols returned non-200')

    print('[verify_startup] GET /stock/AAPL')
    r = client.get('/stock/AAPL')
    if r.status_code != 200:
        _fail(f'/stock/AAPL returned {r.status_code}')
    detail = r.json()
    for key in REQUIRED_ROW_KEYS:
        if key not in detail:
            _fail(f'/stock/AAPL detail row missing required key {key}')

    print('[verify_startup] OK: all contract checks passed')


if __name__ == '__main__':
    main()
