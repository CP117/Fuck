
from app.services.quote_cache import save_quote, get_cached_quote


def test_quote_cache_roundtrip():
    save_quote('AAPL', {'last_price': 200.0, 'previous_close': 198.5, 'captured_at_utc': '2026-05-16T22:00:00+00:00', 'source': 'yfinance'})
    cached = get_cached_quote('AAPL')
    assert cached is not None
    assert cached['symbol'] == 'AAPL'
    assert cached['last_price'] == 200.0
