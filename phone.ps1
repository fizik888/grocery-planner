param([switch]$ShowLogin)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$ts = Join-Path $env:ProgramFiles 'Tailscale\tailscale.exe'
$dns = (& $ts status --json | ConvertFrom-Json).Self.DNSName.TrimEnd('.')
Write-Host "Android: https://$dns/shop.html"
Write-Host 'Access: devices.json (no password)'
if ($ShowLogin) {
    Read-Host "Press Enter to close" | Out-Null
    exit
}
$env:PYTHONPATH = "$PSScriptRoot\.serverdeps;$PSScriptRoot\.testdeps"
Write-Host 'PC: http://127.0.0.1:5000/'
& python serve_phone.py
