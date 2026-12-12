param([Parameter(Mandatory=$true)][switch]$ConfirmRemove,[string]$Db=(Join-Path $env:LOCALAPPDATA 'YakIndex/index.sqlite3'))
$ErrorActionPreference='Stop'
if(!$ConfirmRemove){throw 'Explicit -ConfirmRemove required'}
$marker=Get-Content -Raw (Join-Path $PSScriptRoot 'installed.json')|ConvertFrom-Json
if([IO.Path]::GetFullPath($marker.install_dir) -ne [IO.Path]::GetFullPath($PSScriptRoot)){throw 'Installation marker mismatch'}
& (Join-Path $PSScriptRoot 'venv/Scripts/python.exe') -m yakindex.launcher stop --db $Db
if($LASTEXITCODE -ne 0){throw 'Owned server stop not verified'}
& (Join-Path $PSScriptRoot 'YakIndex-Tray.ps1') -Db $Db -CloseExisting
if($LASTEXITCODE -ne 0){throw 'Tray closure not verified'}
& (Join-Path $PSScriptRoot 'YakIndex-Shortcut.ps1') -Remove
if($LASTEXITCODE -ne 0){throw 'Shortcut cleanup failed'}
$target=$PSScriptRoot
if([IO.Path]::GetFullPath($Db).StartsWith($target+'\',[StringComparison]::OrdinalIgnoreCase)){throw 'Database resides inside install directory; move it first'}
Set-Location (Split-Path $target)
Remove-Item -LiteralPath $target -Recurse -Force
Write-Output 'Application removed. User database and evidence outside installation retained.'
