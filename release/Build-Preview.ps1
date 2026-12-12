$ErrorActionPreference='Stop'
Set-Location (Split-Path $PSScriptRoot)
$dev=Join-Path $env:LOCALAPPDATA 'YakIndex/dev'
$vp=Join-Path $dev 'venv/Scripts/python.exe'
$node=Join-Path $dev 'node-v26.15.0-win-x64'
$env:PATH="$node;$env:PATH"
$head=(git rev-parse HEAD).Trim()
& $vp release/build.py --out (Join-Path $dev ('release-'+$head.Substring(0,12)))
exit $LASTEXITCODE
