# tunnel_watcher.ps1
# Background watcher invoked by start.bat after cloudflared is launched.
#
# Purpose: if cloudflared takes longer than the 12-second pre-launch wait
# to negotiate, this script keeps tailing its log file for up to 3 minutes
# and rewrites app/data/public_url.txt the moment the trycloudflare.com URL
# appears, so the dashboard banner picks it up automatically.
#
# Why a separate .ps1 instead of inline `powershell -Command "..."`:
# Windows cmd.exe's tokenizer mis-parses `{` immediately after `for(...)`
# when the whole script is jammed into a single nested-quote command line,
# producing "Start-Sleep was unexpected at this time" syntax errors. A
# standalone .ps1 invoked via `-File` has clean quoting and is easier to
# debug.
#
# Usage (invoked by start.bat):
#   powershell -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass \
#     -File tunnel_watcher.ps1 <cfd_log_path> <public_url_file_path>

param(
    [Parameter(Mandatory = $true)] [string] $LogPath,
    [Parameter(Mandatory = $true)] [string] $OutPath
)

# 180 polls at 1s = 3-minute deadline.
for ($i = 0; $i -lt 180; $i++) {
    Start-Sleep 1
    $m = Select-String `
        -Path $LogPath `
        -Pattern 'https://[a-z0-9-]+\.trycloudflare\.com' `
        -AllMatches `
        -ErrorAction SilentlyContinue `
        | Select-Object -First 1
    if ($m) {
        $url = $m.Matches[0].Value
        # Preserve any LAN/localhost lines the launcher already wrote;
        # only strip the OLD (stale) trycloudflare URL line if present.
        $existing = Get-Content $OutPath -ErrorAction SilentlyContinue
        $rest = @()
        if ($existing) {
            foreach ($l in $existing) {
                if ($l -notmatch 'trycloudflare\.com') {
                    $rest += $l
                }
            }
        }
        Set-Content -Path $OutPath -Value (@($url) + $rest)
        break
    }
}
