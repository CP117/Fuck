import yfinance as yf
from concurrent.futures import ThreadPoolExecutor
from app.config import settings
from app.services.universe_service import get_symbol_identity
from app.services.provider_session import mark_provider_failure
from app.services.quote_cache import get_cached_quote, cached_quote_is_usable, quote_age_seconds, save_quote
from app.services.scoring_service import score_from_prices, download_quotes, fetch_live_snapshot, fetch_intraday_shape
from app.services.crypto_provider_service import fetch_coingecko_snapshot
from app.utils.normalize import normalize_result_row
from app.utils.time import utcnowiso

# Module-level pool reused across calls; sized small because each manual refresh
# only needs 3-4 parallel slots and we don't want to compete with the scanner.
_DETAIL_FETCH_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix='detail-fetch')


def _build_fundamentals(seed: dict) -> dict:
    return {
        'sector': seed.get('sector') or 'unknown',
        'industry': seed.get('industry') or 'unknown',
        'market_cap': seed.get('marketCap') or 0,
        'trailing_pe': seed.get('trailingPE') or 0,
        'forward_pe': seed.get('forwardPE') or 0,
        'profit_margin': seed.get('profitMargins') or 0,
        'return_on_equity': seed.get('returnOnEquity') or 0,
        'debt_to_equity': seed.get('debtToEquity') or 0,
        'current_ratio': seed.get('currentRatio') or 0,
        'revenue_growth': seed.get('revenueGrowth') or 0,
        'dividend_yield': seed.get('dividendYield') or 0,
    }


def _fundamentals_seed(identity: dict, info: dict) -> dict:
    return {
        'shortName': info.get('shortName') or identity.get('name') or '',
        'exchange': info.get('exchange') or identity.get('exchange') or 'unknown',
        'sector': info.get('sector') or 'unknown',
        'industry': info.get('industry') or 'unknown',
        'marketCap': info.get('marketCap') or 0,
        'trailingPE': info.get('trailingPE') or 0,
        'forwardPE': info.get('forwardPE') or 0,
        'profitMargins': info.get('profitMargins') or 0,
        'returnOnEquity': info.get('returnOnEquity') or 0,
        'debtToEquity': info.get('debtToEquity') or 0,
        'currentRatio': info.get('currentRatio') or 0,
        'revenueGrowth': info.get('revenueGrowth') or 0,
        'dividendYield': info.get('dividendYield') or 0,
        'previousClose': info.get('previousClose') or 0,
        'open': info.get('open') or 0,
        'dayLow': info.get('dayLow') or 0,
        'dayHigh': info.get('dayHigh') or 0,
        'currentPrice': info.get('currentPrice') or info.get('regularMarketPrice') or 0,
        'volume': info.get('volume') or info.get('regularMarketVolume') or 0,
        'averageVolume': info.get('averageVolume') or info.get('averageVolume10days') or 0,
        'bid': info.get('bid') or 0,
        'ask': info.get('ask') or 0,
    }


def _fetch_info(base_symbol: str) -> dict:
    if not settings.use_live_provider:
        return {}
    try:
        ticker = yf.Ticker(base_symbol)
        return ticker.info or {}
    except Exception as exc:
        mark_provider_failure(str(exc))
        return {}


def get_symbol_detail(symbol: str, force_live: bool = False, market: str = 'stocks') -> dict:
    identity = get_symbol_identity(symbol, market)
    base_symbol = identity.get('symbol', (symbol or '').upper())

    # ---------------------------------------------------------------
    # Phase 26.36: snapshot-store is the source of truth.
    # If the symbol already has a scored row in the in-memory snapshot
    # AND the user didn't explicitly request `force_live`, return THAT
    # row.  The detail panel's job is to surface the same composite
    # score, freshness, and provider source the leaderboard is showing
    # — NOT to re-score from scratch with a separate fetch path that
    # silently disagrees.  The old re-fetch path is preserved below
    # for force_live=True (manual refresh button) and for symbols
    # that haven't been scored yet (cold-start detail view).
    # ---------------------------------------------------------------
    if not force_live:
        from app.services.snapshot_store import lookup_snapshot_row
        snap_row = lookup_snapshot_row(base_symbol, market)
        if snap_row is not None:
            # Backfill fundamentals if the snapshot row didn't carry
            # them (the batch scorer skips fundamentals on the
            # cheap-pass).  We use a NON-blocking lookup for this so
            # the detail open is instant.
            fb = snap_row.get('factor_breakdown') or {}
            if not (fb.get('fundamentals') or {}).get('sector'):
                # Use whatever the universe service already cached;
                # don't trigger a yf.Ticker.info live call (slow,
                # rate-limit-prone).
                fb['fundamentals'] = _build_fundamentals(_fundamentals_seed(identity, {}))
                snap_row['factor_breakdown'] = fb
            # Mark this response so the frontend can distinguish
            # "leaderboard-mirrored detail" from "freshly re-scored
            # detail" (e.g., for a small "synced with leaderboard"
            # indicator if desired).
            snap_row['detail_source'] = 'snapshot_mirror'
            snap_row['fresh_rescore'] = False
            # `score_revision_utc` is the score's own write timestamp
            # from when the batch scored it; leave it untouched so the
            # detail panel's "as of" matches the row.
            return normalize_result_row(snap_row)
        # No snapshot row yet (cold-start view of an unscored symbol)
        # — fall through to the original fetch+score path below.

    # -----------------------------------------------------------------
    # Original re-fetch + re-score path.  Hit when force_live=True
    # (user clicked Refresh) or when the symbol simply isn't in the
    # snapshot yet.  Parallelizes the 4 independent slow HTTP fetches
    # so manual-refresh latency goes from sequential 4*HTTP_RTT
    # (~30-60s) to max(HTTP_RTT) (~5-15s).
    # -----------------------------------------------------------------
    def _safe_intraday():
        try:
            return fetch_intraday_shape(base_symbol, market) or {}
        except Exception:
            return {}

    def _safe_daily():
        # Phase 22 fix: previously this returned None for crypto, which
        # left reaction_clustering / volume_sentiment / IOB stuck in the
        # "insufficient_history" warming state on every crypto manual
        # refresh.  yfinance returns 90d daily OHLCV for major crypto
        # tickers, and the daily_history_service has a CryptoCompare
        # fallback for the tail.  Run the same fetch for both markets.
        try:
            from app.services.daily_history_service import get_daily_history
            return get_daily_history(base_symbol, allow_fetch=True)
        except Exception:
            return None

    def _safe_live():
        if not settings.use_live_provider:
            return None
        try:
            if force_live:
                return fetch_live_snapshot(base_symbol, market)
            return download_quotes([base_symbol], market).get(base_symbol)
        except Exception as exc:
            mark_provider_failure(str(exc))
            return None

    def _safe_crypto_extra():
        if market != 'crypto':
            return {}
        try:
            return fetch_coingecko_snapshot(base_symbol) or {}
        except Exception:
            return {}

    # NOTE: we skip yf.Ticker.info on the manual-refresh path. It's the slowest
    # call (10-30s) and the data it provides (sector, industry, marketCap, PE
    # ratios) is also returned by the periodic scanner via the universe cache,
    # so the detail panel will inherit it from the row that's already in the
    # in-memory pool. The intraday shape + live snapshot cover everything we
    # need for fresh pricing & scoring.
    fut_shape = _DETAIL_FETCH_POOL.submit(_safe_intraday)
    fut_daily = _DETAIL_FETCH_POOL.submit(_safe_daily)
    fut_live = _DETAIL_FETCH_POOL.submit(_safe_live)
    fut_cg = _DETAIL_FETCH_POOL.submit(_safe_crypto_extra)
    shape = fut_shape.result()
    daily_hist = fut_daily.result()
    live_quote = fut_live.result()
    cg = fut_cg.result()

    info = {}
    if shape:
        info = {**info, **{k: v for k, v in shape.items() if v not in (None, '', 0)}}
    if cg:
        info = {**info, **cg}
    fundamentals_seed = _fundamentals_seed(identity, info)
    row = None

    if live_quote:
        save_quote(base_symbol, live_quote)
        row = score_from_prices(identity, float(live_quote.get('last_price') or 0.0), float(live_quote.get('previous_close') or 0.0), 'yfinance-detail', 0, live_quote.get('captured_at_utc'), fundamentals_info=fundamentals_seed, use_real_options=True, daily_hist=daily_hist)
        row['score_revision_utc'] = utcnowiso()
        row['fresh_rescore'] = True
        row['provider_outcome'] = live_quote.get('provider_outcome', 'live_success')
        row['preview_only'] = bool(live_quote.get('preview_only', False))
    elif not force_live:
        cached = get_cached_quote(base_symbol)
        if cached and cached_quote_is_usable(cached):
            age = quote_age_seconds(cached)
            row = score_from_prices(identity, float(cached.get('last_price') or 0.0), float(cached.get('previous_close') or 0.0), 'cache-detail', age, cached.get('captured_at_utc'), fundamentals_info=fundamentals_seed, use_real_options=True, daily_hist=daily_hist)
            row['score_revision_utc'] = utcnowiso()
            row['fresh_rescore'] = False
            row['provider_outcome'] = 'cache_fallback'

    if row is None:
        cached = get_cached_quote(base_symbol)
        if cached and cached_quote_is_usable(cached):
            age = quote_age_seconds(cached)
            row = score_from_prices(identity, float(cached.get('last_price') or 0.0), float(cached.get('previous_close') or 0.0), 'cache-detail', age, cached.get('captured_at_utc'), provider_note='forced live failed; using cached last-good quote' if force_live else 'cached last-good quote', fundamentals_info=fundamentals_seed, use_real_options=True, daily_hist=daily_hist)
            row['score_revision_utc'] = utcnowiso()
            row['fresh_rescore'] = False
            row['provider_outcome'] = 'cache_after_live_failed' if force_live else 'cache_fallback'
            row['preview_only'] = False
            row['state'] = 'degraded' if force_live else row.get('state', 'ready')
        else:
            row = {
                'symbol': base_symbol,
                'name': fundamentals_seed.get('shortName') or identity.get('name') or base_symbol,
                'exchange': fundamentals_seed.get('exchange') or identity.get('exchange') or 'unknown',
                'final_score': 0.0,
                'tier': 'D',
                'final_direction': 'Neutral',
                'resolution_label': '1D',
                'factor_breakdown': {'fundamentals': _build_fundamentals(fundamentals_seed), 'market': {'last_price': 0, 'previous_close': 0, 'change_pct': 0, 'age_seconds': 0, 'source': 'unavailable', 'provider_note': 'No live quote available for forced rescan and no cached last-good quote' if force_live else 'No live or cached quote available'}},
                'as_of_utc': '',
                'age_seconds': 0,
                'freshness_label': 'stale',
                'stale': True,
                'data_source': 'unavailable',
                'preview_only': market == 'crypto',
                'state': 'degraded',
                'score_revision_utc': utcnowiso(),
                'fresh_rescore': False,
                'provider_outcome': 'live_failed' if force_live else 'unavailable',
            }

    row['name'] = fundamentals_seed.get('shortName') or row.get('name')
    row['exchange'] = fundamentals_seed.get('exchange') or row.get('exchange')
    fb = row.get('factor_breakdown') or {}
    fb['fundamentals'] = _build_fundamentals(fundamentals_seed)
    row['factor_breakdown'] = fb
    ratings = (fb.get('ratings') or {})
    row['algorithm_ratings'] = {
        'momentum': ratings.get('momentum', {'score': 0, 'rating': 'Unknown'}),
        'quality': ratings.get('quality', {'score': 0, 'rating': 'Unknown'}),
        'trend': ratings.get('trend', {'score': 0, 'rating': 'Unknown'}),
        'stability': ratings.get('stability', {'score': 0, 'rating': 'Unknown'}),
    }
    if market == 'crypto' and row.get('provider_outcome') == 'live_success':
        market_fb = ((row.get('factor_breakdown') or {}).get('market') or {})
        if not market_fb.get('previous_close') or not market_fb.get('last_price'):
            row['provider_outcome'] = 'preview_fallback'
            row['preview_only'] = True
    return normalize_result_row(row)
