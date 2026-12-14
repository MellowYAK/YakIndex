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
$activityIcon=[Drawing.SystemIcons]::Information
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
$script:activityState='IDLE'
$script:pulse=$false
$script:mcpState='STOPPED'
$script:mcpConfigured=$false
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
    try{
        $activity=(& $Python -m yakindex.activity --db $Db 2>&1 | Out-String | ConvertFrom-Json)
        $script:activityState=$activity.state;$script:pulse=!$script:pulse
        $activityTitle.Text="Index: $($activity.state)"
        if($activity.state -eq 'RUNNING' -or $activity.state -eq 'RECENT_UPDATE'){$tray.Icon=if($script:pulse){$activityIcon}else{$appIcon};$tray.Text="YakIndex $script:version - INDEX $($activity.state)"}
        elseif($activity.state -eq 'UNCONFIRMED'){$tray.Icon=[Drawing.SystemIcons]::Warning}
    }catch{$activityTitle.Text='Index: UNKNOWN'}
    $start.Enabled=(!$script:busy -and $script:state -eq 'STOPPED')
    $open.Enabled=(!$script:busy -and $script:state -eq 'ACTIVE')
    $activityItem.Enabled=$open.Enabled
    $stop.Enabled=(!$script:busy -and $script:state -eq 'ACTIVE')
    try{
        $mcp=(& $Python -m yakindex.mcp_control status --db $Db 2>&1 | Out-String | ConvertFrom-Json)
        $script:mcpState=$mcp.state;$script:mcpConfigured=$mcp.configured
        $mcpTitle.Text="MCP HTTP: $($mcp.state)" + $(if($mcp.configured){" ($($mcp.role))"})
    }catch{$script:mcpState='UNKNOWN';$mcpTitle.Text='MCP HTTP: UNKNOWN'}
    $mcpStart.Enabled=(!$script:busy -and $script:mcpState -eq 'STOPPED' )
    $mcpStop.Enabled=(!$script:busy -and $script:mcpState -eq 'ACTIVE')
    $mcpAddress.Enabled=$script:mcpConfigured
    $mcpConfig.Enabled=$script:mcpConfigured
    $mcpSettings.Enabled=(!$script:busy -and $script:mcpState -eq 'STOPPED')
    $exit.Enabled=!$script:busy
}
function Begin-Action([string]$action){
    if($script:busy){return}
    $script:busy=$true;$script:action=$action
    $psi=New-Object Diagnostics.ProcessStartInfo
    $psi.FileName=$Python
    if($action.StartsWith('mcp-')){$psi.Arguments='-m yakindex.mcp_control '+$action.Substring(4)+' --db "'+$Db+'"'}else{$psi.Arguments='-m yakindex.launcher '+$action+' --db "'+$Db+'" --port '+$Port+' --no-browser'}
    $psi.UseShellExecute=$false;$psi.CreateNoWindow=$true;$psi.RedirectStandardOutput=$true;$psi.RedirectStandardError=$true
    try{$script:child=[Diagnostics.Process]::Start($psi);$script:out=$script:child.StandardOutput.ReadToEndAsync();$script:err=$script:child.StandardError.ReadToEndAsync()}catch{$script:busy=$false;$script:child=$null;Log $_.Exception.Message}
    Refresh-Tray
}
function Open-Gui {if($script:state -eq 'ACTIVE'){Begin-Action 'open'}}
function Exit-Tray { $script:exiting=$true; if($script:state -eq 'STOPPED' -and $script:mcpState -eq 'STOPPED'){[Windows.Forms.Application]::ExitThread()}else{Begin-Action 'stop'} }
function Show-About {
    try{
        $data=(& $Python -m yakindex.about --db $Db | Out-String | ConvertFrom-Json)
        $form=New-Object Windows.Forms.Form;$form.Text='About YakIndex';$form.Size=New-Object Drawing.Size(690,540);$form.StartPosition='CenterScreen';$form.TopMost=$true
        $box=New-Object Windows.Forms.TextBox;$box.Multiline=$true;$box.ReadOnly=$true;$box.ScrollBars='Vertical';$box.Dock='Fill';$box.Font=New-Object Drawing.Font('Segoe UI',10)
        $lines=@("YakIndex $($data.version)","Engine: $script:state ($script:version)","Installed: $($data.installed_at)","Built: $($data.built_at)","Source: $($data.source_commit)",'','PRODUCT VERSION HISTORY (offline)')
        foreach($r in $data.history){$lines+=@('',"$($r.version) - $($r.status)","Installed: $($r.installed_at)");foreach($group in @('added','fixed','changed')){if($r.$group.Count){$lines+=($group.ToUpper()+':');foreach($n in $r.$group){$lines+=('  - '+$n)}}}}
        $box.Text=$lines -join "`r`n";$form.Controls.Add($box);[void]$form.ShowDialog();$form.Dispose()
    }catch{Log $_.Exception.Message;[void][Windows.Forms.MessageBox]::Show('Version history unavailable.','YakIndex')}
}
function Configure-Mcp {
    try{
        $roots=@((& $Python -m yakindex --db $Db projects | Out-String | ConvertFrom-Json))
        if($LASTEXITCODE -ne 0 -or !$roots.Count){[void][Windows.Forms.MessageBox]::Show('Register a project before enabling MCP.','YakIndex');return}
        $old=(& $Python -m yakindex.mcp_control status --db $Db | Out-String | ConvertFrom-Json)
        $form=New-Object Windows.Forms.Form;$form.Text='YakIndex MCP settings';$form.Size=New-Object Drawing.Size(560,390);$form.StartPosition='CenterScreen';$form.TopMost=$true
        $hint=New-Object Windows.Forms.Label;$hint.Text='Select allowed projects. Local HTTP only; no public exposure.';$hint.SetBounds(12,12,520,25);$form.Controls.Add($hint)
        $list=New-Object Windows.Forms.CheckedListBox;$list.CheckOnClick=$true;$list.SetBounds(12,42,520,190);$form.Controls.Add($list)
        foreach($r in $roots){[void]$list.Items.Add($r.path,($old.roots -contains $r.id))}
        $role=New-Object Windows.Forms.ComboBox;$role.DropDownStyle='DropDownList';$role.SetBounds(12,245,160,28);[void]$role.Items.AddRange(@('read','write','review'));$role.SelectedItem=if($old.role){$old.role}else{'write'};$form.Controls.Add($role)
        $label=New-Object Windows.Forms.Label;$label.Text='read / write proposals / review and restore';$label.SetBounds(182,248,350,25);$form.Controls.Add($label)
        $ok=New-Object Windows.Forms.Button;$ok.Text='Save scope';$ok.SetBounds(12,285,135,30);$ok.DialogResult=[Windows.Forms.DialogResult]::OK;$form.Controls.Add($ok);$form.AcceptButton=$ok
        $cancel=New-Object Windows.Forms.Button;$cancel.Text='Cancel';$cancel.SetBounds(158,285,100,30);$cancel.DialogResult=[Windows.Forms.DialogResult]::Cancel;$form.Controls.Add($cancel);$form.CancelButton=$cancel
        if($form.ShowDialog() -eq [Windows.Forms.DialogResult]::OK){
            if(!$list.CheckedIndices.Count){throw 'Select at least one project'}
            $argv=@('-m','yakindex.mcp_control','configure','--db',$Db,'--role',[string]$role.SelectedItem)
            foreach($i in $list.CheckedIndices){$argv+=@('--root',[string]$roots[$i].id)}
            $out=& $Python @argv 2>&1;if($LASTEXITCODE -ne 0){throw ($out -join "`n")}
        }
    }catch{Log $_.Exception.Message;[void][Windows.Forms.MessageBox]::Show($_.Exception.Message,'YakIndex MCP')}finally{if($form){$form.Dispose()};Refresh-Tray}
}
try{
    $title=Item 'YakIndex - STARTING' $null;$title.Enabled=$false
    $activityTitle=Item 'Index: IDLE' $null;$activityTitle.Enabled=$false
    $start=Item 'Start engine' {Begin-Action 'start'}
    $open=Item 'Open graphical interface' {Open-Gui}
    $activityItem=Item 'Open activity dashboard' {Open-Gui}
    $stop=Item 'Stop engine' {Begin-Action 'stop'}
    [void]$menu.Items.Add((New-Object Windows.Forms.ToolStripSeparator))
    $mcpTitle=Item 'MCP HTTP: STOPPED' $null;$mcpTitle.Enabled=$false
    $mcpSettings=Item 'MCP settings (projects / permissions)' {Configure-Mcp}
    $mcpStart=Item 'Start MCP server' {if(!$script:mcpConfigured){Configure-Mcp};if($script:mcpConfigured){Begin-Action 'mcp-start'}}
    $mcpStop=Item 'Stop MCP server' {Begin-Action 'mcp-stop'}
    $mcpAddress=Item 'Copy MCP endpoint URL' {try{$m=(& $Python -m yakindex.mcp_control status --db $Db | Out-String | ConvertFrom-Json);if($m.url){[Windows.Forms.Clipboard]::SetText($m.url)}}catch{Log $_.Exception.Message}}
    $mcpConfig=Item 'Open MCP configuration folder' {Start-Process explorer.exe -ArgumentList ('"'+(Split-Path $Db)+'"')}
    [void]$menu.Items.Add((New-Object Windows.Forms.ToolStripSeparator))
    $cli=Item 'Open CLI'  {
        $bin=(Split-Path $Python).Replace("'","''");$database=$Db.Replace("'","''")
        $command="`$env:PATH='$bin;'+`$env:PATH; function yi { yakindex --db '$database' @args }; yi --help"
        $encoded=[Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($command))
        Start-Process powershell.exe -ArgumentList '-NoProfile','-NoExit','-EncodedCommand',$encoded
    }
    $logItem=Item 'Open logs' {Start-Process explorer.exe -ArgumentList ('"'+$logs+'"')}
    $refresh=Item 'Refresh status' {Refresh-Tray}
    $about=Item 'About / version history' {Show-About}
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
