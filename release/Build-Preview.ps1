$ErrorActionPreference='Stop'
Set-Location D:\yakindex
$root=$PWD.Path
$dev=Join-Path $env:LOCALAPPDATA 'YakIndex/dev'
$vp=Join-Path $dev 'venv/Scripts/python.exe'
$head=(git rev-parse HEAD).Trim()
if(git status --porcelain){throw 'Commit source before build'}
$out=Join-Path $dev ("release-"+$head.Substring(0,12))
if(Test-Path $out){throw 'Release output already exists; inspect before reuse'}
New-Item -ItemType Directory -Path $out | Out-Null
# Build from a clean archived source tree, never modify original sources.
$src=Join-Path $out 'source'
New-Item -ItemType Directory -Path $src | Out-Null
git archive --format=zip ('--output='+(Join-Path $out 'source.zip')) HEAD
if($LASTEXITCODE -ne 0){throw 'archive failed'}
Expand-Archive -LiteralPath (Join-Path $out 'source.zip') -DestinationPath $src
$node=Join-Path $dev 'node-v26.15.0-win-x64'
$env:PATH="$node;$env:PATH"
Set-Location (Join-Path $src 'ui')
$ErrorActionPreference='Continue'
& (Join-Path $node 'npm.cmd') ci
if($LASTEXITCODE -ne 0){throw 'npm ci failed'}
& (Join-Path $node 'npm.cmd') run build
if($LASTEXITCODE -ne 0){throw 'UI build failed'}
$ErrorActionPreference='Stop'
Set-Location $src
$pkg=Join-Path $src 'src/yakindex'
Copy-Item -Recurse -LiteralPath (Join-Path $src 'ui/dist') -Destination (Join-Path $pkg 'web_static')
New-Item -ItemType Directory -Path (Join-Path $pkg 'notices') | Out-Null
Copy-Item (Join-Path $src 'docs/licenses/graphify/*') (Join-Path $pkg 'notices')
$bundle=Join-Path $out 'bundle'
New-Item -ItemType Directory -Path $bundle | Out-Null
$ErrorActionPreference='Continue'
& $vp -m pip wheel --no-deps --no-build-isolation --wheel-dir $bundle .
if($LASTEXITCODE -ne 0){throw 'wheel build failed'}
$ErrorActionPreference='Stop'
Copy-Item installer/*.ps1,requirements.lock,README.md $bundle
Copy-Item -Recurse integration $bundle
Get-Content docs/licenses/graphify/NOTICE | Set-Content -Encoding UTF8 (Join-Path $bundle 'NOTICE.txt')
# Include all wheel and top-level installer inputs, plus integration documentation in archive.
$items=@(Get-ChildItem -LiteralPath $bundle -File|ForEach-Object {@{name=$_.Name;sha256=(Get-FileHash $_.FullName).Hash.ToLower();bytes=$_.Length}})
$utf=New-Object System.Text.UTF8Encoding($false)
[IO.File]::WriteAllText((Join-Path $bundle 'manifest.json'),(@{version='0.1.0a1';source_commit=$head;files=$items}|ConvertTo-Json -Depth 6),$utf)
$zip=Join-Path $out 'YakIndex-0.1.0a1-windows-x64.zip'
Compress-Archive -Path (Join-Path $bundle '*') -DestinationPath $zip
Set-Location $root
Write-Output "SOURCE_COMMIT=$head"
Write-Output "RELEASE_DIR=$out"
Get-ChildItem -LiteralPath $bundle -File|Select-Object Name,Length
Get-FileHash -LiteralPath $zip
