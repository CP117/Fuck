
from __future__ import annotations
import threading
import time
from app.config import settings
from app.services.batch_service import get_total_batches, get_batch_slice
from app.services.scoring_service import score_symbol_rows
from app.utils.time import utcnow_iso

_status = {
    'enabled': settings.warmer_enabled,
    'running': False,
    'interval_seconds': settings.warmer_interval_seconds,
    'last_cycle_utc': None,
    'warmed_symbols': 0,
    'last_batch': 0,
    'market': 'stocks',
}
_thread = None
_stop = threading.Event()


def _loop():
    batch = 0
    last_market = _status.get('market', 'stocks')
    total_batches = get_total_batches(settings.batch_size, last_market)
    while not _stop.is_set():
        market = _status.get('market', 'stocks')
        if market != last_market:
            batch = 0
            total_batches = get_total_batches(settings.batch_size, market)
            last_market = market
        rows = get_batch_slice(batch, settings.batch_size, market)
        try:
            score_symbol_rows(rows)
            _status['warmed_symbols'] += len(rows)
            _status['last_cycle_utc'] = utcnow_iso()
            _status['last_batch'] = batch
        except Exception:
            _status['last_cycle_utc'] = utcnow_iso()
            _status['last_batch'] = batch
        batch = (batch + 1) % total_batches
        _stop.wait(settings.warmer_interval_seconds)


def start_warmer():
    global _thread
    if not settings.warmer_enabled or (_thread and _thread.is_alive()):
        return
    _status['running'] = True
    _thread = threading.Thread(target=_loop, daemon=True, name='quote-warmer')
    _thread.start()


def stop_warmer():
    _stop.set()
    _status['running'] = False


def warmer_status() -> dict:
    return dict(_status)


def set_warmer_market(market: str = 'stocks') -> None:
    _status['market'] = 'crypto' if str(market).lower() == 'crypto' else 'stocks'
