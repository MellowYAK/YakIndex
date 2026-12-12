param([string]$Db=(Join-Path $env:LOCALAPPDATA 'YakIndex/index.sqlite3'))
$ErrorActionPreference='Stop'
& (Join-Path $PSScriptRoot 'venv/Scripts/python.exe') -m yakindex.launcher stop --db $Db
exit $LASTEXITCODE
