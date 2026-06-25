# CPU Load Reduction Plan
**Goal:** lower steady-state CPU per system tick while preserving correctness, freshness, and the regulatory/options-chain signals the user depends on.

This plan is intentionally **tiered** from "drop-in, no behavior change" → "moderate refactor" → "speculative redesign". Each tier estimates the relative win (very rough — measure before/after with `py-spy top --pid <backend_pid>` to confirm).

---

## Profiling first (do once before implementing anything)

Run for ~60 s while the scanner is at steady state and the autoscan is idle:

```bash
pip install py-spy
py-spy top --pid $(pgrep -f 'uvicorn app.main:app')        # interactive sampler
py-spy record -o /tmp/scanner.svg --duration 60 --pid <pid> # flamegraph SVG
```

Suspected hot spots, in priority order, based on a code-only audit:
1. **Snapshot scoring loop** (`scoring_service.score_*`) — Python-only RSI/MACD/EMA per symbol, called ~100×/2 s = ~50 calls/s.
2. **Snapshot thinning** (`snapshot_store._thin_row`) — runs on every poll over up to 4,750 rows.
3. **Regulatory signal index rebuild** (`signal_service._rebuild_index`) — every 60 s, scans up to 75 k filings.
4. **JSON serialization** of 6 MB snapshot — pure Python `json.dumps`.
5. **Provider stats lock** (`providers/base._stats_lock`) — contended by all in-flight provider calls.
6. **CBOE / Yahoo options-chain HTTP** — blocking calls inside the scoring path.

---

## Tier 1 — Drop-in wins (estimated ~25–40% CPU saved, no behavior change)

### 1.1 Memoize the thinned snapshot row
**Where:** `app/services/snapshot_store.py`, `_thin_row`.
**Why:** every `/api/scan/snapshot` poll re-clones a dict and prunes `factor_breakdown` for every row in the bucket — even rows that didn't change since the last poll. With 4,750 rows × 1–2 polls/s × multiple connected clients, that's the loudest pure-CPU op in the stack.
**How:** cache `(symbol, _snapshot_refreshed_at, compact_mode) -> thinned_dict` in a bounded LRU sized to the bucket cap. Invalidate on `record_batch_rows`. Re-thinning happens only when a row's `_snapshot_refreshed_at` advances.

### 1.2 GZip the snapshot response
**Where:** `app/main.py` — install `fastapi.middleware.gzip.GZipMiddleware` with `minimum_size=4_000`.
**Why:** snapshot payload is ~6 MB JSON; gzip cuts it to ~600 KB. Roughly 10× less network I/O *and* less time spent in `json.dumps` because the response is encoded into a pre-sized buffer.
**Caveat:** uvicorn workers will spend a tiny bit more CPU on compression. Net wins because the JSON encoder is the bigger hog.

### 1.3 Skip re-scoring stable symbols inside the active-scan pool
**Where:** `app/services/result_store.get_results_batch`.
**Why:** the active-scan pool re-scores the top-K symbols every ~5 s even when the underlying quote hasn't changed. Re-scoring is the most expensive operation in the loop.
**How:** maintain a per-symbol "input hash" (quote price + as_of + recent factor inputs). If unchanged AND row is <30 s old, return the cached row instead of recomputing.

### 1.4 Tighten the regulatory rebuild cadence to "on-demand"
**Where:** `app/regulatory/services/signal_service._signal_index_refresher`.
**Why:** the index rebuilds every 60 s even if no new filings landed. On a quiet evening the rebuild is pure waste.
**How:** track `last_inserted_at` on filings/awards (or grab `MAX(rowid)` from each table). Skip the rebuild when neither value advanced since last build. With heavy autoscan it still rebuilds at 60 s; off-hours it can sit idle for hours.

### 1.5 Replace the global `_stats_lock` with a per-provider lock
**Where:** `app/services/providers/base.py`.
**Why:** every provider call acquires the same `threading.Lock()`. With 30+ providers and concurrent scan/options/regulatory threads, this lock serializes everyone.
**How:** keep one lock per provider name (`_locks[provider] = Lock()`). The `_stats` dict is `defaultdict(_new_stat_row)` so per-key locking is safe.

---

## Tier 2 — Moderate refactor (estimated additional ~20–35% saved)

### 2.1 Vectorize the per-symbol indicator math
**Where:** `app/services/scoring_service.py` — RSI, MACD, EMA, ATR calculations done in a Python loop per symbol.
**Why:** the inner loop is `for price in prices: ...` with float math. NumPy can do 250 symbols × 200 bars in one matrix op faster than 1 symbol's Python loop.
**How:** convert the daily-history cache rows to a single `numpy.ndarray` keyed by symbol. Compute indicators per batch (50–100 symbols at once) using vectorized operations. Most projects see 5–10× speedup on this path.

### 2.2 Batch the scoring breakdown's regulatory lookup
**Where:** `scoring_service.py` line ~1181 — each scored symbol does `get_signal_sync(symbol)` (a dict lookup, cheap individually but called ~50/s).
**Why:** cheap on its own, but it forces the GIL to bounce between threads.
**How:** before processing a batch of 100 symbols, do one `dict.copy()` of `_INDEX` and pass that snapshot to all 100 scorers. Eliminates the lock contention and is friendlier to CPU caches.

### 2.3 Convert the options-chain orchestrator to async
**Where:** `app/services/options_chain_service.py`, `cboe_options_provider.get_options_positioning`.
**Why:** both make synchronous `httpx.get()` calls from within scoring threads. While that HTTP is in flight (up to 8 s for CBOE), the worker thread is blocked but not actually computing — it's just waiting on the network.
**How:** convert to `async def`, use `httpx.AsyncClient`, and have the scoring loop await on `asyncio.gather` over a batch of symbols. One async loop replaces N blocked threads. **Caveat:** scoring_service is currently sync; this is more of a Tier-3 refactor in practice.

### 2.4 Reduce the active-scan pool size or refresh interval
**Where:** `app/services/active_scan_pool.py` (or wherever `POOL_SIZE` is defined).
**Why:** the pool re-scores the top-K symbols every few seconds. Doubling the interval (e.g., 5 s → 10 s) ~halves the active-pool CPU with barely-noticeable freshness loss.
**How:** make `MRD_ACTIVE_POOL_REFRESH_SECONDS` an env var (default 10 s in heavy mode, 5 s in interactive mode).

### 2.5 Persist the thinned snapshot to disk and serve `If-None-Match`
**Where:** new endpoint helper.
**Why:** if 5 browser tabs are open, each independently polls `/api/scan/snapshot` and the backend re-thins + re-serializes 5×. With `ETag` / `If-None-Match`, 304 responses skip all of that.
**How:** compute a content hash on every snapshot rebuild; serve `ETag: "<hash>"`. Frontend already sends `If-None-Match` if instructed.

---

## Tier 3 — Speculative redesigns (estimated 40–60% saved but bigger blast radius)

### 3.1 WebSocket diff stream replacing polling
**Why:** every 3–5 s poll re-sends the entire 6 MB (or 600 KB gzipped) payload. A WebSocket can push **only** rows that changed since the last frame — typically 5–50 rows. Estimated network: 50× reduction. Estimated CPU: 5–8× reduction (no full serialization, no full re-thin).
**Cost:** adds dependency on websockets lib, requires frontend rewrite of `refreshCycle()`, breaks the "static HTML + JSON polling" architectural simplicity the user values.

### 3.2 Move regulatory index to a background process with a shared mmap'd file
**Why:** the regulatory rebuild is independent of scoring. Today it shares the FastAPI process. Moving it to the existing `standalone_runner.py` and exposing the index via a mmap'd JSON file decouples its CPU spikes from the scanner. The user already has a "decoupled mode" (REGULATORY_INPROCESS=0); this just makes the IPC zero-cost.

### 3.3 Tier-based scoring depth
**Why:** rows scored <50 don't need options chain, Greeks, or factor breakdowns — the user will never see them on page 1. Currently every symbol gets the same full treatment.
**How:** two-pass scoring. Pass 1 = cheap (price + volume + momentum) → assigns a tier. Pass 2 = expensive (options + regulatory + reactions) **only for rows in the top 5 tiers** (~30% of universe). Estimated savings: 60–70% of expensive-path CPU.

### 3.4 Switch from `cpython` to `pypy` for the scoring worker
**Why:** scoring is hot Python loops. PyPy is typically 4–6× faster on this kind of workload.
**Cost:** loses C-extension compat (numpy/pandas/yfinance), so this is a separate "scoring-only" PyPy worker that fetches data from the main process via IPC. Substantial complexity.

---

## Recommended sequencing

1. **Profile first** with py-spy (10 minutes).
2. **Land Tier 1.1, 1.2, 1.5** in one PR — drop-in wins, ~25 % CPU reduction, zero behavior change. (1–2 days of work.)
3. **Measure again.** If CPU is acceptable, stop.
4. **Land Tier 1.3, 1.4** in a second PR — adds smarter caching gating. (1 day.)
5. **Tier 2.1 (numpy vectorization)** is the next big win and worth 1–2 weeks.
6. **Tier 3** only if monitoring shows the scanner falling behind the sweep cadence at peak load. The architectural cost is real and most users won't need this.

---

## Quick wins available *right now* (env-var only, no code change)

These already exist as toggles and can be turned on without redeploy:

- `COUNTER_ROTATE_INTERVAL_SECONDS=600` (default 300) — half as many rotations.
- `DB_PRUNE_INTERVAL_SECONDS=21600` (default 3600) — prune every 6 h instead of hourly.
- `REGULATORY_INPROCESS=0` (already default) — keeps the regulatory monitor in a separate process.
- `MRD_AUTO_TUNNEL_ON_STARTUP=0` — skip the cloudflared spawn loop entirely if you don't need the public URL.
- Lower the autoscan ticker cap: open the settings page and set `universe_autoscan_max_tickers` to e.g. 1500 instead of 0/uncapped.

Together these can shave another 5–10 % off steady-state CPU with no code changes.
