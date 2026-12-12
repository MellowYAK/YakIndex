param([Parameter(Mandatory=$true)][string]$Python,[string]$InstallDir,[switch]$NoShortcut)
$ErrorActionPreference='Stop'
$argsList=@((Join-Path $PSScriptRoot 'install.py'),'--python',$Python)
if($InstallDir){$argsList+=@('--install-dir',$InstallDir)}
if($NoShortcut){$argsList+='--no-shortcut'}
& $Python @argsList
exit $LASTEXITCODE
