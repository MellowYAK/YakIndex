param([string]$Db=(Join-Path $env:LOCALAPPDATA 'YakIndex/index.sqlite3'),[int]$Port=8765,[switch]$NoBrowser)
$ErrorActionPreference='Stop'
$vp=Join-Path $PSScriptRoot 'venv/Scripts/python.exe'
$argsList=@('-m','yakindex.launcher','start','--db',$Db,'--port',"$Port")
if($NoBrowser){$argsList+='--no-browser'}
& $vp @argsList
exit $LASTEXITCODE
