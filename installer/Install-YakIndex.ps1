param([Parameter(Mandatory=$true)][string]$Python,[string]$InstallDir,[switch]$NoShortcut,[string]$ActivateFrom,[string]$Db)
$ErrorActionPreference='Stop'
$argsList=@((Join-Path $PSScriptRoot 'install.py'),'--python',$Python)
if($InstallDir){$argsList+=@('--install-dir',$InstallDir)}
if($NoShortcut){$argsList+='--no-shortcut'}
if($ActivateFrom){$argsList+=@('--activate-from',$ActivateFrom)}
if($Db){$argsList+=@('--db',$Db)}
& $Python @argsList
exit $LASTEXITCODE
