#!/usr/bin/env bash
# ============================================================
#  Market Refinement Dashboard - Regulatory Monitor (standalone)
# ============================================================
#  Runs the SEC + USAspending insider/contract autoscan as a
#  SEPARATE process from the main scanner so the 7,000-ticker
#  sweep can't starve the price scanner of CPU / socket budget.
#
#  Writes to the SAME SQLite database (data/regulatory.db) the
#  main app reads from; the main app polls the database every
#  60s to refresh its in-process composite-score nudge index.
#
#  Usage:
#    1) First launch the main app via ./start.sh (in another
#       terminal).
#    2) Then run this script:  ./start_regulatory.sh
#       - Reuses the same .venv as the main app
#       - Loads settings from the regulatory.db `settings` table
#       - Honors toggles set via the main UI's Settings panel
#       - Press Ctrl+C to stop the runner; main app keeps going
#
#  Notes:
#    - You DON'T have to run this script. The main app already
#      reads + serves regulatory data from the DB. Run this script
#      only if you want fresh insider/award rows to flow in
#      automatically.
#    - You can also set `REGULATORY_INPROCESS=1` before starting
#      the main app to fall back to the old single-process mode
#      (not recommended for long-running scans).
# ============================================================
set -uo pipefail
cd "$(dirname "$0")"

echo ""
echo "============================================================"
echo " Regulatory Monitor (standalone runner) - starting"
echo "============================================================"
echo ""

if [ ! -x ".venv/bin/python" ]; then
  echo "[ERROR] .venv/bin/python not found."
  echo "        Run ./start.sh first to bootstrap the environment."
  exit 1
fi

# Inherit any user-tuned env (e.g. REGULATORY_HTTP_GAP_MS overrides)
exec ".venv/bin/python" -m app.regulatory.standalone_runner
