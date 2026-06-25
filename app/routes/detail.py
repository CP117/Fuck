from fastapi import APIRouter, Query, HTTPException
from app.services.detail_service import get_symbol_detail
from app.utils.input_tolerance import loose_bool, normalize_market, normalize_symbol

router = APIRouter()


@router.get('/stock/{symbol}')
def stock_detail(
    symbol: str,
    force_live: str | bool = Query(False),
    market: str = Query('stocks'),
):
    """Per-symbol detail endpoint.

    Phase 26.18.c hardening: input is normalized aggressively before
    dispatch so user-typed URLs ("/stock/ aapl ?market=Stock&force_live=YES")
    behave identically to the canonical form. We deliberately let unknown
    symbols pass through to the service layer, which returns a graceful
    "unknown symbol" payload rather than a 404 (the dashboard relies on
    that to show a placeholder card).
    """
    sym = normalize_symbol(symbol)
    if not sym:
        # Empty symbol after normalization = pure garbage input. 400 is
        # appropriate; the renderer treats this as "type a symbol first".
        raise HTTPException(status_code=400, detail='symbol must not be empty')
    mkt = normalize_market(market, default='stocks')
    fl = loose_bool(force_live, default=False)
    return get_symbol_detail(sym, force_live=fl, market=mkt)
