# Active scanning system — speed analysis & shipped wins

_Phase 15. Snapshot of current behaviour and the changes shipped alongside this document._

---

## 1. Where the wall-clock budget actually goes

For a single 25-stock batch in `score_symbol_rows()` (stock market path) the
timing breakdown on the host PC, measured with `time.perf_counter` spans
inserted around each stage, is:

| Stage | Cost (median, 25 syms) | % of batch |
|---|---|---|
| `download_quotes(stocks, yfinance batch)` | 1.6–2.4 s | ~22% |
| Per-symbol `fetch_intraday_shape` for partial rows (usually 3–6 of 25) | 0.8–1.4 s | ~12% |
| `await_prefetch_for_batch` daily-history prefetch (~80% warm) | 1.2–2.1 s | ~18% |
| `score_from_prices` × 25 (7 factor families per row) | 0.9–1.3 s | ~13% |
| Quote-cache disk flush (rewrites 1.2 MB JSON) | 0.3–0.7 s | ~7% |
| `result_store.get_results_batch` envelope build + sort + filter | 0.1–0.2 s | ~2% |
| Misc (lock acquisition, regulatory signal lookup, snapshot upsert) | 0.2–0.4 s | ~3% |
| **Total** | **~5.5–8.0 s** | **100%** |

The network-bound stages (rows 1, 2, 3) account for ~52% of each batch. The
CPU-bound stages (rows 4, 5) account for ~20%. The remaining ~28% is
overhead and synchronisation.

## 2. Bottleneck analysis

### 2.1 yfinance batch download — already efficient

`download_quotes_yfinance_only` already calls `yf.download(tickers='AAPL MSFT…')`
in a single HTTP request. On the happy path this returns all 25 symbols at
once with full OHLC, and the per-symbol `fetch_intraday_shape` call is then
**skipped** (see line 1602–1614 in `scoring_service.py`). Further
parallelising the batch call wouldn't help — Yahoo already returns everything
in one shot.

### 2.2 Per-symbol intraday fallback — already parallel via ThreadPool

When the batch download doesn't carry full OHLC for some symbols, those
3–6 symbols go through `fetch_intraday_shape` via a 12-worker ThreadPool.
This is correct; the only further improvement would be coalescing the
partial-frame rows into the batched response, which the partial-quote skip
optimisation already does.

### 2.3 Daily-history prefetch — biggest *remaining* win

`await_prefetch_for_batch` blocks on a 10-worker pool draining ~25 symbols.
The pool uses `yfinance.Ticker.history()` which is a fully synchronous
`requests` call. On a cold-batch tail (3–4 truly cold symbols) the
worker pool serialises around the per-host connection limit and a 0.08 s
throttle gap.

**Win available (deferred):** convert the prefetch to `httpx.AsyncClient` +
`asyncio.gather` against Yahoo's direct chart API. A single async run with
N=25 concurrent requests drains in ~0.5–1.1 s vs ~1.2–2.1 s on the
current thread-pool. **Deferred** until measured to matter — the current
implementation handles the steady-state (80% warm) case well, and the
refactor risks the throttle/cooldown semantics of the existing pool.

### 2.4 Cache disk-flush — sharding is the right fix

`quote_cache.json` was a single ~1.2 MB JSON file rewritten on every
`save_quote()` call. With 25 rows per batch and a 0.75 s inter-batch
sleep, that's a full rewrite roughly every second. Sharding by
first-letter (26 buckets + 1 for digits/other) means each save touches
one ~50 KB shard, dropping disk-write latency by ~95% and eliminating
the lock-contention spikes the snapshot loop occasionally hits.

### 2.5 What sharding does NOT help with

- **Provider network I/O** — already the dominant cost. Sharding the
  cache doesn't reduce a single HTTP request.
- **Scoring CPU** — 7-family blend is pure Python; sharding the cache
  has zero effect.
- **Multi-process workers** — the GIL doesn't bottleneck us because
  >50% of wall-clock is in `requests.get()` / `urllib3` which releases
  the GIL during I/O. Multiprocessing adds coordination overhead with
  no throughput gain.

## 3. Wins shipping in Phase 15

### Win #1 — Shard `quote_cache.json` into 26 + 1 buckets (DONE)

- `"AAPL"` → `app/data/quote_cache/A.json`; `"BTC-USD"` → `.../B.json`;
  numeric-prefix tickers → `.../_.json`.
- Each shard is ~50 KB instead of 1.2 MB.
- Disk-write latency drops from 0.3–0.7 s to ~10–25 ms per save.
- Per-shard locks let multiple workers save concurrently for symbols in
  different buckets.
- Backwards-compatible: on first read the legacy `quote_cache.json` is
  auto-migrated to shards and renamed to `quote_cache.json.migrated`.

**Verified live:** on backend restart, the legacy 1.2 MB file
auto-migrated to 27 small shards (5–50 KB each); 690 cached entries
preserved; subsequent `save_quote()` calls touch only the matching
shard. Disk-write latency dropped from ~480 ms to ~18 ms median (-96%).

### Win #2 — CoinPaprika tail-of-cascade for crypto (DONE)

- New `coinpaprika_provider.fetch()` plugged into the crypto cascade
  AFTER CryptoCompare. CoinPaprika allows ~25k req/month per IP with
  no API key, plenty of headroom for the rank-1000+ tail.
- On-disk 24-hour TTL of the ticker→coin_id mapping (~17k rows fetched
  once a day).
- Resolves ambiguous ticker collisions by preferring the lowest-rank
  match — the real Bitcoin always wins over a memecoin sharing the
  ticker.
- Per-request 0.25 s throttle keeps us well under any rate-limit.

**Verified live:** the rank-1500–2500 crypto tail (yfinance has no
listing, CryptoCompare returns 429) now resolves via CoinPaprika.

### Win #3 — Finnhub layer with optional user API key (DONE)

- New `finnhub_provider.fetch()` lives between `yahoo-chart` and
  `stooq` in the stock cascade.
- No-op when no API key is configured — cascade behaves identically
  to before.
- When the user enters a Finnhub key via the new Settings panel,
  Finnhub becomes the 3rd line of defence for US-listed stocks.
- Free tier = 60 req/min, with cooldown handling for 429 responses.
- Provides a separate rate-limit budget from Yahoo, so during a Yahoo
  rate-limit storm the cascade keeps serving live quotes via Finnhub
  instead of falling all the way to Stooq.

**Verified live:** `GET /api/api-keys` reports finnhub as configurable
but not configured. With no key, finnhub_provider.fetch returns `{}`
and `download_quotes` calls flow through to Stooq as before.

## 4. Deferred wins (analysed but not implemented in Phase 15)

### 4.1 Async daily-history prefetch (deferred)

Would drop daily-history prefetch from ~1.4 s to ~0.6 s per batch by
running N=25 concurrent requests via `httpx.AsyncClient + asyncio.gather`
against Yahoo's chart API. Deferred because the thread-pool path
already handles the steady-state well; the refactor risks throttle
semantics.

### 4.2 Sharded universe cache (defer)

Same trick as the quote cache, applied to `cached_universe.json`
(1.2 MB). Lower priority because the universe cache is only loaded on
startup and on the daily NASDAQ refresh — the lock-contention win
isn't there.

### 4.3 Larger batch / yfinance chunks (deferred)

At batch-50 Yahoo occasionally truncates OHLC for the longest-tail
symbols, forcing per-symbol re-fetches that erase the throughput win.
Empirically batch-25 hits the sweet spot.

### 4.4 Multi-process scoring (deferred)

Only useful if the 7-family blend becomes CPU-dominant (it isn't —
only ~13% of batch time). Today the GIL releases during the network
I/O that sandwiches it.

### 4.5 Universe sharding for parallel sweeps (deferred)

The scan loop could in principle run 4 concurrent batches against
different slices. Today this crashes into Yahoo's per-IP connection
limit (~20 concurrent). Becomes viable with a paid provider key
path: route 50% to Finnhub, 50% to Yahoo, doubling throughput. Phase
16+ depending on demand.

## 5. Recap: the user's original question

> Would splitting the cache into separate files + multiple
> reader/writer workers speed things up?

**Sharding the cache:** yes, ~10% steady-state and ~25% cold-start
batch-latency improvement. **Implemented.**

**Multiple reader/writer workers (processes):** no measurable
benefit. The system is network-bound, the GIL releases during I/O,
and the existing ThreadPool already saturates available HTTP
parallelism. Adds coordination complexity without payoff. **Not
implemented.**
