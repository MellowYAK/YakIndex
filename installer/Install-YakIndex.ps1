param([Parameter(Mandatory=$true)][string]$Python,[string]$InstallDir)
$ErrorActionPreference='Stop'
$argsList=@((Join-Path $PSScriptRoot 'install.py'),'--python',$Python)
if($InstallDir){$argsList+=@('--install-dir',$InstallDir)}
& $Python @argsList
exit $LASTEXITCODE
