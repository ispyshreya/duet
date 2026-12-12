<#
 Starts Duet's web interface: builds the frontend if needed, then runs the backend.
   .\launch.ps1              build if web\dist is missing, then serve on http://127.0.0.1:8765
   .\launch.ps1 -Rebuild     force a frontend rebuild
   .\launch.ps1 -Dev         backend + Vite dev server (hot reload) on http://127.0.0.1:5173
 Extra backend options go after --:  .\launch.ps1 -- --port 8770 --max-active 2
#>
param([switch]$Rebuild, [switch]$Dev, [Parameter(ValueFromRemainingArguments)]$Rest)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$py = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { throw "No virtual environment at $py. Create it and run: pip install -r requirements.txt -r requirements-web.txt" }
$web = Join-Path $root 'web'
if (-not (Test-Path (Join-Path $web 'node_modules'))) { Push-Location $web; npm install; Pop-Location }
$extra = @($Rest | Where-Object { $_ -and $_ -ne '--' })
if ($Dev) {
  $vite = Start-Process -PassThru -NoNewWindow -WorkingDirectory $web npm -ArgumentList 'run', 'dev'
  Write-Host "Vite dev server: http://127.0.0.1:5173 (sign in with the link printed below, but with port 5173)"
  try { & $py -m duet_web --no-browser @extra } finally { if (-not $vite.HasExited) { taskkill /PID $vite.Id /T /F | Out-Null } }
} else {
  if ($Rebuild -or -not (Test-Path (Join-Path $web 'dist\index.html'))) { Push-Location $web; npm run build; Pop-Location }
  & $py -m duet_web @extra
}
