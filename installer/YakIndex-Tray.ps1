param([string]$Db=(Join-Path $env:LOCALAPPDATA 'YakIndex/index.sqlite3'),[int]$Port=8765,[string]$Python=(Join-Path $PSScriptRoot 'venv/Scripts/python.exe'),[switch]$CheckOnly,[switch]$CloseExisting)
$ErrorActionPreference='Stop'
$Db=[IO.Path]::GetFullPath($Db)
if($CheckOnly){
    & $Python -m yakindex.launcher status --db $Db --port $Port --no-browser
    exit $LASTEXITCODE
}
$exe=Join-Path $PSScriptRoot 'YakIndex.exe'
if(!(Test-Path -LiteralPath $exe -PathType Leaf)){throw 'NATIVE_TRAY_REQUIRED'}
$arguments=@('--db',$Db,'--port',[string]$Port,'--python',$Python)
if($CloseExisting){$arguments+= '--close-existing'}
& $exe @arguments
exit $LASTEXITCODE
