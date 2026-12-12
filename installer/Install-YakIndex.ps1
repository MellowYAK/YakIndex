param([Parameter(Mandatory=$true)][string]$Python,[string]$InstallDir=(Join-Path $env:LOCALAPPDATA 'YakIndex/app/0.1.0a2'))
$ErrorActionPreference='Stop'
$source=$PSScriptRoot
$manifest=Get-Content -Raw -Encoding UTF8 (Join-Path $source 'manifest.json')|ConvertFrom-Json
foreach($f in $manifest.files){
    if($f.name -ne [IO.Path]::GetFileName($f.name)){throw 'Unsafe manifest path'}
    $file=Join-Path $source $f.name
    if(!(Test-Path -LiteralPath $file -PathType Leaf) -or (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLower() -ne $f.sha256){throw "Hash mismatch: $($f.name)"}
}
$Python=(Get-Item -LiteralPath $Python).FullName
$version=& $Python -c "import sys;print('.'.join(map(str,sys.version_info[:2])))"
if($LASTEXITCODE -ne 0 -or $version -ne '3.12'){throw 'Python 3.12 required'}
$target=[IO.Path]::GetFullPath($InstallDir)
if(Test-Path -LiteralPath $target){throw 'Installation directory already exists. Choose a new version directory.'}
New-Item -ItemType Directory -Path $target | Out-Null
& $Python -m venv (Join-Path $target 'venv')
if($LASTEXITCODE -ne 0){throw 'venv failed'}
$vp=Join-Path $target 'venv/Scripts/python.exe'
$ErrorActionPreference='Continue'
& $vp -m pip install --requirement (Join-Path $source 'requirements.lock')
if($LASTEXITCODE -ne 0){throw 'Dependency installation failed'}
$wheel=@($manifest.files|Where-Object {$_.name -like 'yakindex-*.whl'})
if($wheel.Count -ne 1){throw 'Expected exactly one YakIndex wheel'}
& $vp -m pip install --no-deps (Join-Path $source $wheel[0].name)
if($LASTEXITCODE -ne 0){throw 'Wheel installation failed'}
& $vp -m pip check
if($LASTEXITCODE -ne 0){throw 'Dependency check failed'}
$ErrorActionPreference='Stop'
foreach($name in @('Start-YakIndex.ps1','Stop-YakIndex.ps1','Uninstall-YakIndex.ps1','README.md','requirements.lock','manifest.json','NOTICE.txt')){Copy-Item -LiteralPath (Join-Path $source $name) -Destination $target}
[IO.File]::WriteAllText((Join-Path $target 'installed.json'),(@{version=$manifest.version;source_commit=$manifest.source_commit;wheel_sha256=$wheel[0].sha256;install_dir=$target;installed_at=(Get-Date -Format o)}|ConvertTo-Json))
Write-Output "Installed $($manifest.version) to $target"
