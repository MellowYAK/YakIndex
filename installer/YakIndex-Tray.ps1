param([string]$Db=(Join-Path $env:LOCALAPPDATA 'YakIndex/index.sqlite3'),[int]$Port=8765,[string]$Python=(Join-Path $PSScriptRoot 'venv/Scripts/python.exe'),[switch]$CheckOnly,[switch]$CloseExisting)
$ErrorActionPreference='Stop'
$Db=[IO.Path]::GetFullPath($Db)
$hash=[Security.Cryptography.SHA256]::Create()
$key=[BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($Db.ToUpperInvariant()))).Replace('-','')
$hash.Dispose()
$mutexName="Local\YakIndex.Tray.$key"
$eventName="Local\YakIndex.Tray.Close.$key"
if($CloseExisting){
    try{$ev=[Threading.EventWaitHandle]::OpenExisting($eventName)}catch [Threading.WaitHandleCannotBeOpenedException]{exit 0}
    try{[void]$ev.Set()}finally{$ev.Dispose()}
    try{$m=[Threading.Mutex]::OpenExisting($mutexName)}catch [Threading.WaitHandleCannotBeOpenedException]{exit 0}
    try{if(!$m.WaitOne(40000)){throw 'Tray did not exit'};$m.ReleaseMutex()}finally{$m.Dispose()}
    exit 0
}
if(!(Test-Path -LiteralPath $Python -PathType Leaf)){throw 'YakIndex Python not found'}
function Invoke-Launcher([string]$Action){
    $lines=& $Python -m yakindex.launcher $Action --db $Db --port $Port --no-browser 2>&1
    if($LASTEXITCODE -ne 0){throw ($lines -join "`n")}
    return (($lines -join "`n")|ConvertFrom-Json)
}
if($CheckOnly){Invoke-Launcher 'status' | ConvertTo-Json -Compress;exit 0}
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$created=$false
$mutex=New-Object Threading.Mutex($true,$mutexName,[ref]$created)
if(!$created){$mutex.Dispose();exit 0}
$closeEvent=New-Object Threading.EventWaitHandle($false,[Threading.EventResetMode]::AutoReset,$eventName)
$appIcon=New-Object Drawing.Icon((Join-Path $PSScriptRoot 'YakIndex.ico'))
$tray=New-Object Windows.Forms.NotifyIcon
$menu=New-Object Windows.Forms.ContextMenuStrip
$timer=New-Object Windows.Forms.Timer
$timer.Interval=2500
$script:busy=$false
$script:exiting=$false
$script:child=$null
$script:action=''
$script:version='unknown'
$script:state='STARTING'
$logs=Join-Path (Split-Path $Db) 'logs'
[void](New-Item -ItemType Directory -Force $logs)
$logPath=Join-Path $logs 'tray.log'
function Log([string]$message){Add-Content -LiteralPath $logPath -Value ("{0:o} {1}" -f [DateTime]::UtcNow,$message)}
function Item([string]$label,[scriptblock]$click){$i=New-Object Windows.Forms.ToolStripMenuItem($label);if($click){$i.Add_Click($click)};[void]$menu.Items.Add($i);return $i}
function Refresh-Tray {
    try{$s=Invoke-Launcher 'status';$script:version=if($s.version){$s.version}else{'unknown'};$script:state=$s.state}catch{$script:state='UNKNOWN';Log $_.Exception.Message}
    $title.Text="YakIndex $script:version - $script:state"
    $tray.Text=$title.Text.Substring(0,[Math]::Min(63,$title.Text.Length))
    $tray.Icon=if($script:state -eq 'ACTIVE'){$appIcon}elseif($script:state -eq 'STOPPED'){[Drawing.SystemIcons]::Application}else{[Drawing.SystemIcons]::Warning}
    $start.Enabled=(!$script:busy -and $script:state -eq 'STOPPED')
    $open.Enabled=(!$script:busy -and $script:state -eq 'ACTIVE')
    $stop.Enabled=(!$script:busy -and $script:state -eq 'ACTIVE')
    $exit.Enabled=!$script:busy
}
function Begin-Action([string]$action){
    if($script:busy){return}
    $script:busy=$true;$script:action=$action
    $psi=New-Object Diagnostics.ProcessStartInfo
    $psi.FileName=$Python;$psi.Arguments='-m yakindex.launcher '+$action+' --db "'+$Db+'" --port '+$Port+' --no-browser'
    $psi.UseShellExecute=$false;$psi.CreateNoWindow=$true;$psi.RedirectStandardOutput=$true;$psi.RedirectStandardError=$true
    try{$script:child=[Diagnostics.Process]::Start($psi);$script:out=$script:child.StandardOutput.ReadToEndAsync();$script:err=$script:child.StandardError.ReadToEndAsync()}catch{$script:busy=$false;$script:child=$null;Log $_.Exception.Message}
    Refresh-Tray
}
function Open-Gui {if($script:state -eq 'ACTIVE'){Begin-Action 'open'}}
function Exit-Tray { $script:exiting=$true; if($script:state -eq 'STOPPED'){[Windows.Forms.Application]::ExitThread()}else{Begin-Action 'stop'} }
try{
    $title=Item 'YakIndex - STARTING' $null;$title.Enabled=$false
    $start=Item 'Start engine' {Begin-Action 'start'}
    $open=Item 'Open graphical interface' {Open-Gui}
    $stop=Item 'Stop engine' {Begin-Action 'stop'}
    [void]$menu.Items.Add((New-Object Windows.Forms.ToolStripSeparator))
    $cli=Item 'Open CLI' {
        $bin=(Split-Path $Python).Replace("'","''");$database=$Db.Replace("'","''")
        $command="`$env:PATH='$bin;'+`$env:PATH; function yi { yakindex --db '$database' @args }; yi --help"
        $encoded=[Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($command))
        Start-Process powershell.exe -ArgumentList '-NoProfile','-NoExit','-EncodedCommand',$encoded
    }
    $logItem=Item 'Open logs' {Start-Process explorer.exe -ArgumentList ('"'+$logs+'"')}
    $refresh=Item 'Refresh status' {Refresh-Tray}
    $exit=Item 'Exit YakIndex' {Exit-Tray}
    $tray.ContextMenuStrip=$menu;$tray.Icon=[Drawing.SystemIcons]::Application;$tray.Text='YakIndex - STARTING';$tray.Visible=$true
    $tray.Add_DoubleClick({Open-Gui})
    $timer.Add_Tick({
        if($script:child -and $script:child.HasExited){
            $code=$script:child.ExitCode;$detail=$script:out.GetAwaiter().GetResult();$errText=$script:err.GetAwaiter().GetResult();$script:child.Dispose();$script:child=$null;$script:busy=$false
            if($code -ne 0){Log ("Launcher $script:action failed: $errText");$tray.ShowBalloonTip(4000,'YakIndex','Action failed; see local logs.',[Windows.Forms.ToolTipIcon]::Warning)}
            Refresh-Tray
            if($script:exiting){if($script:state -eq 'STOPPED'){[Windows.Forms.Application]::ExitThread();return};$script:exiting=$false}
        }else{Refresh-Tray}
        if(!$script:busy -and $closeEvent.WaitOne(0)){Exit-Tray}
    })
    Refresh-Tray
    if($script:state -eq 'STOPPED'){Begin-Action 'start'}
    $timer.Start();[Windows.Forms.Application]::Run()
}finally{$timer.Stop();$tray.Visible=$false;$timer.Dispose();$tray.Dispose();$appIcon.Dispose();$menu.Dispose();$closeEvent.Dispose();$mutex.ReleaseMutex();$mutex.Dispose()}
