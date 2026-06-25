@echo off
REM ============================================================
REM  Market Refinement Dashboard - Regulatory Monitor (standalone)
REM ============================================================
REM  Runs the SEC + USAspending insider/contract autoscan as a
REM  SEPARATE process from the main scanner so the 7,000-ticker
REM  sweep can't starve the price scanner of CPU / socket budget.
REM
REM  Writes to the SAME SQLite database (data\regulatory.db) the
REM  main app reads from; the main app polls the database every
REM  60s to refresh its in-process composite-score nudge index.
REM
REM  Usage:
REM    1) Launch the main app first via start.bat (in another
REM       window).
REM    2) Double-click this script:  start_regulatory.bat
REM       - Reuses the same venv as the main app
REM       - Loads settings from the regulatory.db `settings` table
REM       - Honors toggles set via the main UI's Settings panel
REM       - Press Ctrl+C to stop the runner; main app keeps going
REM
REM  Notes:
REM    - You DON'T have to run this script. The main app already
REM      reads + serves regulatory data from the DB. Run this script
REM      only if you want fresh insider/award rows to flow in
REM      automatically.
REM    - You can also set REGULATORY_INPROCESS=1 before starting
REM      the main app to fall back to the old single-process mode
REM      (not recommended for long-running scans).
REM ============================================================

setlocal
cd /d "%~dp0"
title Regulatory Monitor (standalone)

echo.
echo ============================================================
echo  Regulatory Monitor (standalone runner) - starting
echo ============================================================
echo.

if not exist ".\venv\Scripts\python.exe" (
    echo [ERROR] .\venv\Scripts\python.exe not found.
    echo         Run start.bat first to bootstrap the environment.
    pause
    exit /b 1
)

".\venv\Scripts\python.exe" -m app.regulatory.standalone_runner

echo.
echo Regulatory monitor stopped.
pause
endlocal
