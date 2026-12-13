param([string]$Desktop=[Environment]::GetFolderPath('DesktopDirectory'),[switch]$Remove)
$ErrorActionPreference='Stop'
$native=Join-Path $PSScriptRoot 'YakIndex.exe'
if(Test-Path $native){$mode=if($Remove){'--remove-shortcut'}else{'--shortcut'};& $native $mode --desktop $Desktop;exit $LASTEXITCODE}
if(!$Desktop){throw 'Interactive user desktop unavailable'}
$tray=Join-Path $PSScriptRoot 'YakIndex-Tray.ps1'
$path=Join-Path $Desktop 'YakIndex.lnk'
$ws=New-Object -ComObject WScript.Shell
$arguments='-NoProfile -STA -WindowStyle Hidden -File "'+$tray+'"'
if(Test-Path -LiteralPath $path){
    $old=$ws.CreateShortcut($path)
    if($Remove){if($old.Arguments -eq $arguments){Remove-Item -LiteralPath $path};exit 0}
    if($old.Arguments -ne $arguments){
        $match=[regex]::Match($old.Arguments,'-File "([^"]+)"$')
        if(!$match.Success -or [IO.Path]::GetFileName($match.Groups[1].Value) -ne 'YakIndex-Tray.ps1'){throw 'Existing unrelated YakIndex shortcut; not overwritten'}
        $marker=Join-Path (Split-Path $match.Groups[1].Value) 'installed.json'
        if(!(Test-Path -LiteralPath $marker)){throw 'Existing shortcut ownership not verified'}
        $oldMarker=Get-Content -Raw -LiteralPath $marker|ConvertFrom-Json
        if([IO.Path]::GetFullPath($oldMarker.install_dir) -ne [IO.Path]::GetFullPath((Split-Path $match.Groups[1].Value)) -or !$oldMarker.version -or !$oldMarker.wheel_sha256){throw 'Existing shortcut ownership not verified'}
    }
}elseif($Remove){exit 0}
[void](New-Item -ItemType Directory -Force $Desktop)
$link=$ws.CreateShortcut($path)
$link.TargetPath=Join-Path $PSHOME 'powershell.exe';$link.Arguments=$arguments;$link.WorkingDirectory=$PSScriptRoot;$link.Description='YakIndex local engine and tray';$link.IconLocation=(Join-Path $PSScriptRoot 'YakIndex.ico')+',0';$link.Save()
Write-Output $path
