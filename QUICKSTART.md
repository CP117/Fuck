# Market Refinement Dashboard — Quick Start

A self-contained FastAPI scanner that ranks ~12,300 US tickers (full NASDAQ +
NYSE) across 7 factor families (momentum, quality, trend, stability, plus the
five Phase 4/5 ultra-scanner families: trend/volume delta, institutional
confluence, options positioning, institutional order block, dark pool proxy)
and a reaction-clustering engine with per-zone classification, all served to a
vanilla HTML/JS dashboard at `http://localhost:8001/ui`.

No cloud services, no API keys, no database server required.

---

## 1. Prerequisites

- **Python 3.11 or newer** (3.12 / 3.13 work).  
  Windows: install from https://www.python.org/downloads/ and tick *Add Python to PATH*.  
  macOS:   `brew install python@3.12`  
  Linux:   `sudo apt install python3.11 python3.11-venv` (or equivalent).

- Roughly **500 MB** free disk (most of it is the Python virtualenv).

- An outbound internet connection on first launch so `yfinance`, the
  Yahoo Chart fallback, Stooq and the nasdaqtrader.com canonical listing can
  be reached.  All providers are free and require no credentials.

---

## 2. Launch

### Windows
```
1. Unzip the package somewhere with no spaces in the path.
2. Double-click  start.bat
```
First run takes 2-4 minutes to build the virtualenv and install
FastAPI / pandas / yfinance / numpy / requests.  Subsequent runs start in
under five seconds.

The dashboard opens automatically at http://localhost:8001/ui (or 8011 if
8001 is already in use).

### macOS / Linux
```
1. Unzip the package.
2. chmod +x start.sh    # one-time
3. ./start.sh
```

### What's happening under the hood

`start.bat` / `start.sh` will:

1. Locate a Python 3.11+ interpreter on your machine.
2. Create an isolated virtual environment in `venv\` (Windows) or `.venv/`
   (mac/linux) on first run.
3. Install everything in `requirements.txt`.
4. Pick a free port (8001 by default; 8011 if 8001 is busy).
5. Launch `uvicorn app.main:app` against that port.
6. Open `http://localhost:<port>/ui` in your default browser.

---

## 2b. Accessing from another device (phone / tablet / laptop)

The launcher prints THREE kinds of URL at startup. Pick the one that
matches the device you want to connect from.

### Local — same machine
```
http://localhost:8001/ui
```

### LAN — phone / tablet / other PC on the *same* WiFi
The launcher enumerates every network interface and prints one line per
LAN address it finds:
```
http://192.168.1.42:8001/ui       (any device on this LAN)
http://10.0.0.17:8001/ui          (any device on this LAN)
```
The backend binds to `0.0.0.0`, so any of those addresses works. On
first connection Windows may pop up a firewall prompt — click *Allow*
once and every subsequent connection goes through silently. No router
configuration needed for same-LAN access.

### Public — ANY device on ANY network
This is new in Phase 13. The launcher automatically starts a **Cloudflare
Quick Tunnel** alongside `uvicorn` and prints a public URL like:
```
PUBLIC URL (works from ANY network - share with anyone):
   https://random-hyphenated-words.trycloudflare.com/ui
```

Send that URL to anyone, anywhere. They can open it on their phone
over cellular, on a laptop in a different city, on a friend's WiFi —
no router port-forwarding, no DDNS, no account, no signup. Cloudflare
maintains the secure HTTPS tunnel; their traffic flows through it
straight into your local backend.

**What you need to know:**

- **One-time download:** the first time you run `start.bat` / `start.sh`
  the launcher downloads `cloudflared.exe` (~30 MB) from Cloudflare's
  GitHub releases. This is Cloudflare's official open-source tunnel
  client. After the one-time download it's cached next to `start.bat`
  and reused.
- **The URL is regenerated every time** you restart the app. The old
  URL stops working the moment you press Ctrl+C. This is normal for
  Cloudflare's "quick" tunnels — they're designed for sharing during a
  session, not as a permanent address.
- **Anyone with the URL can connect.** There is no built-in
  authentication. Don't post the URL publicly (Discord, Twitter, etc.)
  unless you genuinely want anyone on the internet to be able to read
  your scanner output. Sharing it with one or two trusted people via
  DM / iMessage / Signal is fine.
- **Need a stable URL or auth?** Sign up for a free Cloudflare account
  and replace the quick-tunnel command in `start.bat` / `start.sh` with
  a "named tunnel" (`cloudflared tunnel create ...`) — that gives you a
  permanent `https://mrd.yourdomain.com` URL with optional
  Cloudflare-Access SSO. Out of scope for this packaged build but
  fully supported by the same `cloudflared` binary already on disk.
- **If `cloudflared` can't be downloaded** (offline first run, corp
  firewall blocking GitHub, etc.) the launcher prints a warning and
  carries on with local + LAN access only. Re-run the launcher once
  you have internet and it'll pick up the binary automatically.

---

## 3. What you'll see

- **Ranked results table** — scans the entire combined universe of
  ~12,300 tickers in batches of 25-100.  Each row shows the composite
  final score, tier (A/B/C/D), direction, the three quick-glance
  factor pills (Inst./Opts./DP), the live provenance badge
  (YFINANCE / YAHOO CHART / STOOQ / CACHE / STALE-OK), freshness,
  age, and top-25 persistence count.
- **Detail panel** — click any row.  Surfaces:
    - composite + four algorithm ratings (momentum, quality, trend, stability)
    - all seven factor-family cards with explanations
    - the reaction-clustering map with dominant-zone classification
      (PROPEL / REJECT / CHOP / NEUTRAL) and probability bars
    - a per-zone list with mini probability bars for every detected zone
    - **Refresh now** button (forces a fresh quote pull)
    - **Run backtest** button (walk-forward classifier evaluation,
      returns hit rate vs random baseline + confusion matrix)
- **Sidebar** —
    - Search any ticker by symbol or name
    - Preset filters, direction / tier / score sliders
    - Extended factor filters (institutional bias, options bias,
      gamma level, reaction outcome, zone tier, volume-sentiment bias,
      effort-vs-result, conviction)
    - Sort by any extended metric
    - Add your own symbol to the universe (persists across restarts)
    - Stock / Crypto / Tracked-top-25 view toggle
    - Manual refresh, apply / clear filters

---

## 3b. Regulatory monitor (optional, decoupled writer)

The Regulatory Monitor (insider filings + federal contract awards) now runs
as a **separate** background process so its 7,000-ticker SEC + USAspending
auto-scan can't compete with the main price scanner for CPU or socket budget.
This is the recommended setup for multi-day continuous operation.

**The main app already reads + serves regulatory data from `data/regulatory.db`
even without this runner.** Start the runner only when you want fresh
insider/award rows to flow in automatically.

Windows (after `start.bat` is running, open a second window):
```
start_regulatory.bat
```

macOS / Linux (in a second terminal):
```
./start_regulatory.sh
```

The runner:
- Reuses the same `.venv` / `venv` as the main app
- Reads settings from `data/regulatory.db` (toggle the autoscan from the
  main UI's Regulatory Settings panel — no restart needed)
- Pre-warms the ticker → CIK map from `data/sec_ticker_cik.json`
- Persists every insider filing + USAspending award + alert back into
  the SQLite DB the main app polls every 60 s
- Press `Ctrl+C` to stop the runner — the main app keeps going

**Legacy / single-process fallback:** set `REGULATORY_INPROCESS=1` before
launching the main app to revert to the old behaviour where the scheduler
runs inside the FastAPI process. Not recommended for runs longer than a
few hours; the asyncio loop contention is what caused scanner stalls at
~2,700 stocks in pre-Phase-21 builds.

---

## 4. Running the tests (optional)

The project ships with 59 pytest cases that cover the data contract, provider
fallback, options chain handling, the reaction-clustering engine, and every
Phase 5 endpoint.

Windows:
```
venv\Scripts\python.exe -m pytest -q
```
macOS / Linux:
```
.venv/bin/python -m pytest -q
```
Expected: **59 passed**.

---

## 5. Project layout

```
market-refinement-dashboard\
  start.bat            Windows automated startup
  start.sh             macOS / Linux automated startup
  start_regulatory.bat Windows: launch the decoupled regulatory writer
  start_regulatory.sh  macOS / Linux: launch the decoupled regulatory writer
  requirements.txt     Python dependencies
  pytest.ini           Test runner config
  QUICKSTART.md        This file
  README.md            Original drop notes
  plan.md              Full delivery log
  app\                 FastAPI source (routes, services, models, utils)
  frontend\            Vanilla HTML/JS dashboard served at /ui
  data\                On-disk caches (universe, quotes, NASDAQ listing,
                       user-added symbols)
  tests\               Pytest suite (test_*.py)
  verify_startup.py    Real-route contract smoke test
  backend\server.py    Supervisor entrypoint shim (re-exports app.main:app)
```

---

## 6. Troubleshooting

- **"Python is not recognized"** — install Python 3.11+ and re-open the
  terminal so the new PATH takes effect.
- **Port 8001 busy** — the launcher automatically falls back to 8011.
  If both are busy, edit `start.bat` / `start.sh` and change the `PORT`
  variable.
- **First batch is empty** — the very first scan polls live providers,
  so it may take 10-20 seconds before rows appear.  Subsequent batches
  are served from cache and are near-instant.
- **Backtest says "unavailable"** — that ticker has not yet entered the
  active-scan pool, so its daily history has not been cached.  Open the
  detail panel and let it sit for a minute, or pin the symbol via
  *Add symbol to universe*; once it appears in the live top-10 pages,
  daily history will be pulled and the backtest will succeed.
- **"Crypto coin says `state=degraded`"** — the rank-500+ tail of the
  ranked crypto universe sometimes has zero coverage on Yahoo, CoinGecko
  *and* CryptoCompare.  The scanner now falls back to the 90-day daily
  history cache for those rows so they still score, but a handful of very
  obscure / brand-new tokens may legitimately have no data anywhere; they
  will show `state=degraded` and a 50.0 score until a provider catches up.
- **Wipe local caches** — delete the files inside `data\` (except
  `cached_universe.json` and `cached_crypto_universe.json`); they are
  rebuilt automatically.
- **Force re-install of dependencies** — delete `.deps_installed` and
  re-run the start script.

---
## 7. Long-run tuning (Phase 26.6 env vars)

The dashboard is designed to run for weeks at a time. Two automated
housekeeping jobs run in the background:

| Env var                            | Default | What it controls |
| ---------------------------------- | ------- | ---------------- |
| `COUNTER_ROTATE_INTERVAL_SECONDS`  | `21600` (6h) | How often provider call/hit/miss/error counters are reset to 0. `last_*_utc` timestamps and circuit-breaker state are preserved. |
| `DB_PRUNE_INTERVAL_SECONDS`        | `86400` (24h) | How often the housekeeping DB prune runs. |
| `REGULATORY_RETENTION_DAYS`        | `180`   | Insider filings + USAspending awards older than this are pruned from `regulatory.db`. Reduce to `90` if the DB grows past your liking; bump to `365` if you need a longer audit trail. |
| `PREDICTION_RETENTION_DAYS`        | `90`    | Resolved predictions older than this are pruned from `saved_predictions.db`. **Open / unresolved predictions are NEVER pruned.** |
| `REGULATORY_INPROCESS`             | unset   | When set to `1`, runs the SEC + USAspending fetcher inside the main process. Otherwise it must be launched separately via `start_regulatory.bat` / `start_regulatory.sh`. |
| `MRD_PUBLIC_URL_FILE`              | `app/data/public_url.txt` | Override path for the captured cloudflared/LAN URL list. |
| `MRD_TWO_PASS_SCORING`             | `1`     | **Phase 26.18 / Tier 3.3.** Enables two-pass scoring: every symbol gets a cheap Pass 1 (core composite only); only the top `MRD_FULL_SCORE_TOP_PCT` % (plus active-scan-pool and regulatory-flagged rows) are re-scored in Pass 2 with the full extended factor families + narratives. Set to `0` to disable and behave like the legacy single-pass code. |
| `MRD_FULL_SCORE_TOP_PCT`           | `30`    | **Phase 26.18 / Tier 3.3.** Percentile cut-off for Pass 2 promotion. `30` = top 30 % of pass-1 rows by score get the full-depth re-score; lower values save more CPU but show fewer rows with full factor detail on the lower-ranked side of the leaderboard. Set to `100` to effectively disable the gate (every row gets Pass 2). |
| `MRD_OPTIONS_PREFETCH_WORKERS`     | `6`     | **Phase 26.18 / Tier 2.3.** Thread-pool size used to pre-warm the options-chain cache in parallel for active-scan-pool symbols at the start of each scoring batch. |
| `MRD_OPTIONS_PREFETCH_TIMEOUT`     | `8`     | **Phase 26.18 / Tier 2.3.** Wall-time cap (seconds) on the parallel options-chain prefetch. Workers still in flight when this elapses keep running in the background; the orchestrator just stops waiting. |
| `MRD_ACTIVE_POOL_REFRESH_SECONDS`  | `10`    | **Phase 26.16 / Tier 2.4.** Minimum seconds between active-scan-pool refreshes. Was effectively `~5` (refreshed on every batch); bumping to `10` saves a sort + dict update per batch with no freshness loss (entries already have a 30-min TTL). Set to `0` to disable the throttle. |
| `SNAPSHOT_THIN_CACHE_MAX`          | `12000` | **Phase 26.16 / Tier 1.1.** Bounded LRU size for the compact-snapshot thin-row cache. Each entry is one symbol × one `_snapshot_refreshed_at` version. Reduce if you observe RAM pressure with very large universes; increase if hit rate drops below 80 %. |

On the **Data Providers Health** page (`/providers.html`) the "Counters
last rotated" card shows the timing and lets you force a rotation or
reset all counters with one click.

To set an env var on Windows for one launch:

```cmd
set REGULATORY_RETENTION_DAYS=90 && start.bat
```

On macOS/Linux:

```bash
REGULATORY_RETENTION_DAYS=90 ./start.sh
```

---

## 8. Stopping the server

Press `Ctrl+C` in the terminal window that the launcher opened, or simply
close that window.  The dashboard tab in your browser will then go quiet
and can be closed.
