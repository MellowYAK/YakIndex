using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Diagnostics;
using System.Drawing;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using System.Web.Script.Serialization;
using System.Collections.Generic;
using System.Security.Cryptography;
using System.Text.RegularExpressions;

static class Program {
 static string Home=AppDomain.CurrentDomain.BaseDirectory;
 static string Py=Path.Combine(Home,@"venv\Scripts\python.exe");
 static string Exe=Application.ExecutablePath;
 static string Db=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),@"YakIndex\index.sqlite3");
 static string Port="";
 static JavaScriptSerializer Json {get{return new JavaScriptSerializer(){MaxJsonLength=16777216};}}
 static string Q(string s){return "\""+s.Replace("\"","\\\"")+"\"";}
 static Dictionary<string,object> Parse(string s){return Json.Deserialize<Dictionary<string,object>>(s);}
 static string S(Dictionary<string,object> d,string k){object v;return d!=null&&d.TryGetValue(k,out v)&&v!=null?Convert.ToString(v):"";}
 static object[] A(Dictionary<string,object> d,string k){object v;return d!=null&&d.TryGetValue(k,out v)&&v is System.Collections.IEnumerable&&!(v is string)?((System.Collections.IEnumerable)v).Cast<object>().ToArray():new object[0];}
 static Dictionary<string,object> D(object o){return o as Dictionary<string,object>;}
 static bool B(Dictionary<string,object> d,string k){return S(d,k).ToLowerInvariant()=="true";}
 static string Run(string module,string args){
  var p=new Process();p.StartInfo=new ProcessStartInfo(Py,"-m "+module+" "+args){UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,RedirectStandardError=true,WorkingDirectory=Home};
  using(p){p.Start();var o=p.StandardOutput.ReadToEndAsync();var e=p.StandardError.ReadToEndAsync();if(!p.WaitForExit(args.StartsWith("stop ")||args.StartsWith("shutdown ")?330000:60000))throw new Exception("Command still running; inspect status before retrying.");Task.WaitAll(o,e);if(p.ExitCode!=0)throw new Exception(e.Result.Trim());return o.Result;}
 }
 static string Args(string action){return action+" --db "+Q(Db);}
 static Dictionary<string,object> Engine(string action){return Parse(Run("yakindex.launcher",Args(action)+(Port==""?"":" --port "+Port)+" --no-browser"));}
 static Dictionary<string,object> Mcp(string action){return Parse(Run("yakindex.mcp_control",Args(action)));}
 static string Key(){using(var h=SHA256.Create())return BitConverter.ToString(h.ComputeHash(Encoding.UTF8.GetBytes(Db.ToUpperInvariant()))).Replace("-","");}
 static void Shortcut(bool remove,string desktop){
  if(String.IsNullOrEmpty(desktop))throw new Exception("Desktop unavailable.");
  string path=Path.Combine(desktop,"YakIndex.lnk");dynamic shell=Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
  if(File.Exists(path)){
   dynamic old=shell.CreateShortcut(path);string target=(string)old.TargetPath;string arguments=(string)old.Arguments;string oldHome=null;
   if(String.Equals(Path.GetFileName(target),"YakIndex.exe",StringComparison.OrdinalIgnoreCase))oldHome=Path.GetDirectoryName(target);
   else if(String.Equals(Path.GetFileName(target),"powershell.exe",StringComparison.OrdinalIgnoreCase)){
    var m=Regex.Match(arguments,"-File \"([^\"]+)\"$");if(m.Success&&Path.GetFileName(m.Groups[1].Value)=="YakIndex-Tray.ps1")oldHome=Path.GetDirectoryName(m.Groups[1].Value);
   }
   var marker=oldHome==null?null:Path.Combine(oldHome,"installed.json");
   bool owned=marker!=null&&File.Exists(marker)&&String.Equals(Path.GetFullPath(S(Parse(File.ReadAllText(marker)),"install_dir")),Path.GetFullPath(oldHome),StringComparison.OrdinalIgnoreCase);
   if(!owned)throw new Exception("Existing unrelated shortcut; not changed.");
   if(remove){if(String.Equals(Path.GetFullPath(oldHome),Path.GetFullPath(Home.TrimEnd(Path.DirectorySeparatorChar)),StringComparison.OrdinalIgnoreCase))File.Delete(path);return;}
  }else if(remove)return;
  Directory.CreateDirectory(desktop);dynamic link=shell.CreateShortcut(path);link.TargetPath=Exe;link.Arguments="";link.WorkingDirectory=Home;link.Description="YakIndex local project intelligence";link.IconLocation=Path.Combine(Home,"YakIndex.ico")+",0";link.Save();
 }
 static void Log(string message){try{var dir=Path.Combine(Path.GetDirectoryName(Db),"logs");Directory.CreateDirectory(dir);File.AppendAllText(Path.Combine(dir,"native-tray.log"),DateTime.UtcNow.ToString("o")+" "+message+Environment.NewLine);}catch{}}
 [STAThread] static int Main(string[] args){
  try{
   string desktop=Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
   for(int i=0;i<args.Length;i++){if(args[i]=="--db")Db=Path.GetFullPath(args[++i]);else if(args[i]=="--port")Port=args[++i];else if(args[i]=="--desktop")desktop=args[++i];}
   Db=Path.GetFullPath(Db);
   if(args.Contains("--shortcut")||args.Contains("--remove-shortcut")){Shortcut(args.Contains("--remove-shortcut"),desktop);return 0;}
   string key=Key(),mutexName=@"Local\YakIndex.Tray."+key,eventName=@"Local\YakIndex.Tray.Close."+key;
   if(args.Contains("--close-existing")){try{using(var ev=EventWaitHandle.OpenExisting(eventName))ev.Set();using(var m=Mutex.OpenExisting(mutexName)){if(!m.WaitOne(345000))return 2;m.ReleaseMutex();}}catch(WaitHandleCannotBeOpenedException){}catch(AbandonedMutexException){}return 0;}
   if(args.Contains("--check-only")){Engine("status");return 0;}
   bool created;using(var mutex=new Mutex(true,mutexName,out created)){if(!created)return 0;try{using(var close=new EventWaitHandle(false,EventResetMode.AutoReset,eventName)){Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);Application.Run(new Tray(close));}}finally{mutex.ReleaseMutex();}}
   return 0;
  }catch(Exception e){Log(e.Message);if(!args.Contains("--shortcut")&&!args.Contains("--remove-shortcut")&&!args.Contains("--check-only"))MessageBox.Show(e.Message,"YakIndex");return 1;}
 }
 sealed class Tray:ApplicationContext {
  NotifyIcon icon=new NotifyIcon();ContextMenuStrip menu=new ContextMenuStrip();System.Windows.Forms.Timer timer=new System.Windows.Forms.Timer();
  Icon brand=new Icon(Path.Combine(Home,"YakIndex.ico"));EventWaitHandle close;bool busy,polling,exiting,pulse,first=true;
  Dictionary<string,object> e,m,a;
  System.Windows.Forms.Timer oauthTimer=new System.Windows.Forms.Timer();
  bool oauthPolling,oauthDeciding,oauthFresh;Dictionary<string,object> oauthData;
  HashSet<string> notified=new HashSet<string>(),completedNotified=new HashSet<string>();Form approvalForm;TextBox approvalCode,approvalDetails,approvalHistory;Label approvalStatus;Button approveButton,denyButton;string receiptId="";ToolStripMenuItem title,activity,ms,start,stop,open,mstart,mstop,settings,copy,config,exit;
  ToolStripMenuItem Item(string text,Action action){var i=new ToolStripMenuItem(text);if(action==null)i.Enabled=false;else i.Click+=(s,x)=>action();menu.Items.Add(i);return i;}
  void Sep(){menu.Items.Add(new ToolStripSeparator());}
  public Tray(EventWaitHandle ev){
   close=ev;title=Item("YakIndex - STARTING",null);activity=Item("Index: UNKNOWN",null);start=Item("Start engine",()=>Act(()=>Engine("start")));open=Item("Open graphical interface",()=>Act(()=>Engine("open")));Item("Open activity dashboard",()=>Act(()=>Engine("open")));stop=Item("Stop engine",()=>Act(()=>Engine("stop")));Sep();ms=Item("MCP HTTP: UNKNOWN",null);settings=Item("MCP settings (projects / permissions)",Configure);mstart=Item("Start MCP server",()=>{if(!B(m,"configured"))Configure();if(B(m,"configured"))Act(()=>Mcp("start"));});mstop=Item("Stop MCP server",()=>Act(()=>Mcp("stop")));copy=Item("Copy MCP endpoint URL",()=>{string url=S(m,"public_url");if(url=="")url=S(m,"url");if(url!="")Clipboard.SetText(url);});Item("MCP transport profile",TransportProfile);Item("MCP authentication mode",AuthMode);Item("Copy MCP access token",()=>{if(MessageBox.Show("Copy a private access credential? Only paste into a trusted MCP client.","YakIndex",MessageBoxButtons.YesNo)==DialogResult.Yes){try{Clipboard.SetText(S(Mcp("credential-copy"),"token"));}catch(Exception x){MessageBox.Show(x.Message,"YakIndex MCP");}}});Item("MCP public HTTPS address",PublicOrigin);Item("Approve MCP connection",ApproveMcp);Item("Revoke OAuth connections",()=>{if(MessageBox.Show("Revoke all OAuth clients and tokens?","YakIndex",MessageBoxButtons.YesNo)==DialogResult.Yes)Act(()=>Mcp("oauth-revoke-all"));});config=Item("Open MCP configuration folder",()=>Process.Start("explorer.exe",Q(Path.GetDirectoryName(Db))));Sep();Item("Connection ports",Ports);Item("Open CLI",()=>Process.Start(new ProcessStartInfo("cmd.exe","/K "+Q(Path.Combine(Home,@"venv\Scripts\yakindex.exe"))+" --help"){WorkingDirectory=Path.Combine(Home,@"venv\Scripts")}));Item("Open logs",()=>{string p=Path.Combine(Path.GetDirectoryName(Db),"logs");Directory.CreateDirectory(p);Process.Start("explorer.exe",Q(p));});Item("Refresh status",Poll);Item("About / version history",About);exit=Item("Exit YakIndex",ExitRequest);
   icon.Icon=brand;icon.Text="YakIndex - STARTING";icon.ContextMenuStrip=menu;icon.Visible=true;icon.DoubleClick+=(s,x)=>{if(S(e,"state")=="ACTIVE")Act(()=>Engine("open"));};
   icon.BalloonTipClicked+=(s,x)=>{if(!exiting&&A(oauthData,"pending").Length>0)ApproveMcp();};
   oauthTimer.Interval=2000;oauthTimer.Tick+=(s,x)=>{RenderApproval();PollOAuth();};oauthTimer.Start();
   timer.Interval=1500;timer.Tick+=(s,x)=>{if(!busy&&close.WaitOne(0)){ExitRequest();return;}Poll();};timer.Start();
  }
  async void Poll(){if(polling||busy||exiting)return;polling=true;try{
    var result=await Task.Run(()=>new[]{Engine("status"),Mcp("status"),Parse(Run("yakindex.activity","--db "+Q(Db)))});
    if(exiting)return;e=result[0];m=result[1];a=result[2];Update();
    if(first&&!exiting){first=false;if(S(e,"state")=="STOPPED"||S(e,"state")=="STALE")Act(()=>Engine("start"));}
   }catch(Exception x){Log(x.Message);title.Text="YakIndex - status unavailable";icon.Icon=SystemIcons.Warning;}finally{polling=false;}}
  void Update(){string state=S(e,"state"),v=S(e,"version"),act=S(a,"state"),mc=S(m,"state");title.Text="YakIndex "+v+" - "+state;activity.Text="Index: "+act;ms.Text="MCP HTTP: "+mc+" "+S(m,"role")+" | "+S(m,"auth_mode")+" | "+S(m,"transport_profile");pulse=!pulse;icon.Icon=act=="RUNNING"||act=="RECENT_UPDATE"?(pulse?SystemIcons.Information:brand):state=="ACTIVE"?brand:SystemIcons.Warning;string tip="YakIndex "+v+" - "+(act=="RUNNING"||act=="RECENT_UPDATE"?"INDEX "+act:state);icon.Text=tip.Substring(0,Math.Min(63,tip.Length));start.Enabled=!busy&&(state=="STOPPED"||state=="STALE");stop.Enabled=!busy&&(state=="ACTIVE"||state=="STALE");open.Enabled=!busy&&state=="ACTIVE";mstart.Enabled=!busy&&(mc=="STOPPED"||mc=="STALE");mstop.Enabled=!busy&&(mc=="ACTIVE"||mc=="STALE");settings.Enabled=!busy&&(mc=="STOPPED"||mc=="STALE");copy.Enabled=config.Enabled=B(m,"configured");exit.Enabled=!busy;}
  async void Act(Func<Dictionary<string,object>> action){if(busy||exiting)return;busy=true;Update();try{await Task.Run(action);}catch(Exception x){Log(x.Message);icon.ShowBalloonTip(4000,"YakIndex","Action failed. See local logs.",ToolTipIcon.Warning);}finally{busy=false;Poll();}}
  async void ExitRequest(){if(busy||exiting)return;exiting=true;first=false;timer.Stop();oauthTimer.Stop();if(approvalForm!=null)approvalForm.Close();foreach(ToolStripItem item in menu.Items)item.Enabled=false;title.Text="YakIndex - STOPPING";icon.Text="YakIndex - stopping services";icon.Icon=SystemIcons.Information;
  try{var result=await Task.Run(()=>Engine("stop"));if(S(result,"state")!="STOPPED")throw new Exception("Shutdown not confirmed");ExitThread();}
  catch(Exception x){exiting=false;Log(x.Message);foreach(ToolStripItem item in menu.Items)item.Enabled=true;title.Enabled=activity.Enabled=ms.Enabled=false;timer.Start();oauthTimer.Start();Poll();icon.ShowBalloonTip(6000,"YakIndex","Shutdown not confirmed. Services may still be active; see logs.",ToolTipIcon.Warning);}}
  void About(){try{var d=Parse(Run("yakindex.about","--db "+Q(Db)));var sb=new StringBuilder("YakIndex "+S(d,"version")+"\r\nEngine: "+S(e,"state")+" "+S(e,"version")+"\r\nInstalled: "+S(d,"installed_at")+"\r\nBuilt: "+S(d,"built_at")+"\r\nSource: "+S(d,"source_commit")+"\r\n\r\nPRODUCT VERSION HISTORY (offline)\r\n");foreach(var r in A(d,"history")){var z=D(r);sb.AppendLine("\r\n"+S(z,"version")+" - "+S(z,"status"));sb.AppendLine("Installed: "+S(z,"installed_at"));foreach(string k in new[]{"added","fixed","changed"})foreach(var n in A(z,k))sb.AppendLine(k.ToUpper()+": "+n);}using(var f=new Form(){Text="About YakIndex",Width=690,Height=540,StartPosition=FormStartPosition.CenterScreen}){f.Controls.Add(new TextBox(){Multiline=true,ReadOnly=true,ScrollBars=ScrollBars.Vertical,Dock=DockStyle.Fill,Text=sb.ToString()});f.ShowDialog();}}catch(Exception x){MessageBox.Show(x.Message,"YakIndex");}}
  void Ports(){try{
   var data=Parse(Run("yakindex.ports",Args("status")));
   using(var f=new Form(){Text="YakIndex connection ports",Width=580,Height=310,StartPosition=FormStartPosition.CenterScreen}){
    var target=new ComboBox(){Left=12,Top=12,Width=220,DropDownStyle=ComboBoxStyle.DropDownList};target.Items.AddRange(new[]{"engine","mcp"});target.SelectedIndex=0;
    var info=new Label(){Left=12,Top=49,Width=530,Height=42};var number=new NumericUpDown(){Left=12,Top=100,Width=145,Minimum=1024,Maximum=65535};
    Action refresh=()=>{var v=D(data[(string)target.SelectedItem]);number.Value=Convert.ToInt32(S(v,"configured_port"));info.Text="Saved: "+S(v,"configured_port")+" | Active: "+S(v,"active_port")+" | "+S(v,"state")+"\r\n"+S(v,"url");};target.SelectedIndexChanged+=(a,b)=>refresh();refresh();
    Action<string> save=mode=>{try{data=Parse(Run("yakindex.ports",Args("set")+" --target "+target.SelectedItem+" --mode "+mode+" --port "+number.Value));refresh();MessageBox.Show((string)target.SelectedItem=="engine"?"Saved. Stop/start the engine and reopen the UI to apply.":"Saved. Start MCP and update the tunnel endpoint if needed.","YakIndex");}catch(Exception e){MessageBox.Show(e.Message,"YakIndex");}};
    var manual=new Button(){Left=12,Top=140,Width=150,Text="Save manual port"};manual.Click+=(a,b)=>save("manual");
    var random=new Button(){Left=175,Top=140,Width=160,Text="Choose random port"};random.Click+=(a,b)=>save("random");
    f.Controls.AddRange(new Control[]{target,info,number,manual,random,new Label(){Left=12,Top=186,Width=530,Height=70,Text="MCP must be stopped before changing its port. Engine port applies on restart. Random chooses a free port once and saves it."}});f.ShowDialog();
   }
  }catch(Exception x){Log(x.Message);MessageBox.Show(x.Message,"YakIndex ports");}}
  void TransportProfile(){try{if(S(m,"state")!="STOPPED"&&S(m,"state")!="STALE")throw new Exception("Stop MCP before changing transport.");using(var f=new Form(){Text="MCP transport profile",Width=600,Height=200,StartPosition=FormStartPosition.CenterScreen}){var choices=new ComboBox(){Left=12,Top=45,Width=550,DropDownStyle=ComboBoxStyle.DropDownList};choices.Items.AddRange(new[]{"streamable","streamable-json","stateless","stateless-json","legacy-sse"});choices.SelectedItem=S(m,"transport_profile");if(choices.SelectedIndex<0)choices.SelectedIndex=0;var ok=new Button(){Text="Save",Left=12,Top=110,DialogResult=DialogResult.OK};f.Controls.AddRange(new Control[]{new Label(){Text="Streamable HTTP is recommended. Legacy SSE is for older clients.",Left=12,Top=12,Width=550},choices,ok});f.AcceptButton=ok;if(f.ShowDialog()!=DialogResult.OK)return;m=Parse(Run("yakindex.mcp_control",Args("transport-profile")+" --profile "+choices.SelectedItem));Update();}}catch(Exception x){MessageBox.Show(x.Message,"YakIndex MCP");}}
  void AuthMode(){try{if(S(m,"state")!="STOPPED"&&S(m,"state")!="STALE")throw new Exception("Stop MCP before changing authentication.");using(var f=new Form(){Text="MCP authentication mode",Width=620,Height=250,StartPosition=FormStartPosition.CenterScreen}){var modes=new ComboBox(){Left=12,Top=12,Width=570,DropDownStyle=ComboBoxStyle.DropDownList};modes.Items.AddRange(new[]{"OAuth or bearer (recommended)","Bearer token only","API key (X-API-Key or bearer)","Trusted local read-only (no token)"});string[] keys={"secure","bearer-only","api-key","trusted-local-read"};modes.SelectedIndex=Math.Max(0,Array.IndexOf(keys,S(m,"auth_mode")));var warning=new Label(){Text="Trusted local mode permits any local process to read selected projects. Never publish it without independent authentication. No public origin or write access is allowed.",Left=12,Top=55,Width=570,Height=65};var ok=new Button(){Text="Save",Left=12,Top=140,DialogResult=DialogResult.OK};f.Controls.AddRange(new Control[]{modes,warning,ok});f.AcceptButton=ok;if(f.ShowDialog()!=DialogResult.OK)return;string mode=keys[modes.SelectedIndex];if(mode=="trusted-local-read"&&MessageBox.Show(warning.Text+"\r\nEnable trusted local access?","YakIndex",MessageBoxButtons.YesNo,MessageBoxIcon.Warning)!=DialogResult.Yes)return;m=Parse(Run("yakindex.mcp_control",Args("auth-mode")+" --mode "+mode+(mode=="trusted-local-read"?" --confirm-local-trust":"")));Update();}}catch(Exception x){MessageBox.Show(x.Message,"YakIndex MCP");}}
  void PublicOrigin(){try{if(S(m,"state")!="STOPPED"&&S(m,"state")!="STALE")throw new Exception("Stop MCP before changing the address.");using(var f=new Form(){Text="MCP public HTTPS address",Width=600,Height=180,StartPosition=FormStartPosition.CenterScreen}){var input=new TextBox(){Left=12,Top=48,Width=550,Text=S(m,"public_origin")};var ok=new Button(){Text="Save",Left=12,Top=85,DialogResult=DialogResult.OK};f.Controls.AddRange(new Control[]{new Label(){Text="Enter your HTTPS origin (leave blank for local-only access).",Left=12,Top=12,Width=550},input,ok});f.AcceptButton=ok;if(f.ShowDialog()!=DialogResult.OK)return;string v=input.Text.Trim();if(v.Contains("\"")||v.Contains("\r")||v.Contains("\n"))throw new Exception("Invalid address");m=Parse(Run("yakindex.mcp_control",Args("oauth-origin")+" --origin "+Q(v)));Update();}}catch(Exception x){MessageBox.Show(x.Message,"YakIndex MCP");}}
  static long UnixNow(){return (long)(DateTime.UtcNow-new DateTime(1970,1,1,0,0,0,DateTimeKind.Utc)).TotalSeconds;}
  static long Remaining(Dictionary<string,object> r,string key){long n;return Int64.TryParse(S(r,key),out n)?Math.Max(0,n-UnixNow()):0;}
  bool OAuthActive(){return S(m,"state")=="ACTIVE"&&S(m,"auth_mode")=="oauth-or-bearer";}
  async void PollOAuth(){
   if(oauthPolling||oauthDeciding||exiting)return;
   if(!OAuthActive()){oauthFresh=false;oauthData=null;notified.Clear();RenderApproval();return;}
   oauthPolling=true;
   try{
    var data=await Task.Run(()=>Mcp("oauth-status"));
    if(exiting||!OAuthActive())return;
    oauthData=data;oauthFresh=true;
    var ids=A(data,"pending").Select(D).Where(r=>Remaining(r,"expires_at")>0).Select(r=>S(r,"request_id")).ToArray();
    notified.IntersectWith(ids);bool fresh=false;foreach(string id in ids)if(id!=""&&notified.Add(id))fresh=true;
    var completed=A(data,"recent").Select(D).Where(r=>S(r,"state")=="token_exchanged"||S(r,"state")=="token_refreshed").Select(r=>S(r,"request_id")).ToArray();
    completedNotified.IntersectWith(completed);bool connected=false;foreach(string id in completed)if(id!=""&&completedNotified.Add(id)&&id==receiptId)connected=true;
    if(connected)icon.ShowBalloonTip(5000,"YakIndex MCP","Connection authorized: token exchange completed.",ToolTipIcon.Info);
    if(fresh){icon.ShowBalloonTip(6000,"YakIndex MCP","New OAuth connection request. Review the client and paste its browser code. No access has been granted.",ToolTipIcon.Info);if(approvalForm==null)ShowApproval(false);}
   }catch(Exception){oauthFresh=false;}
   finally{oauthPolling=false;RenderApproval();}
  }
  Dictionary<string,object> SelectedApproval(){
   if(approvalForm==null||!oauthFresh||!OAuthActive())return null;
   string code=approvalCode.Text.Trim();
   if(!Regex.IsMatch(code,@"\A[0-9a-fA-F]{12}\z"))return null;
   return A(oauthData,"pending").Select(D).FirstOrDefault(r=>Remaining(r,"expires_at")>0&&String.Equals(S(r,"pairing"),code,StringComparison.OrdinalIgnoreCase));
  }
  static string Stage(Dictionary<string,object> r){
   string state=S(r,"state");
   if((state=="approved"||state=="callback_issued")&&Remaining(r,"deadline")==0)return "Expired before connection completed";
   switch(state){
    case "approved":return "Approved by you. Waiting for the browser to return to the client.";
    case "callback_issued":return "Authorization code issued. Waiting for token exchange.";
    case "token_exchanged":return "Connection authorized: token exchange completed.";
    case "token_refreshed":return "Connection authorized: token refreshed.";
    case "denied":return "Denied by you. Waiting for browser callback.";
    case "denied_callback":return "Denied. Browser callback issued.";
    case "expired":return "Expired before connection completed.";
    default:return state;
   }
  }
  void RenderApproval(){
   if(approvalForm==null||approvalForm.IsDisposed)return;
   var rows=A(oauthData,"pending").Select(D).Where(r=>Remaining(r,"expires_at")>0).ToArray();
   var selected=SelectedApproval();approveButton.Enabled=denyButton.Enabled=!oauthDeciding&&!exiting&&selected!=null;
   approvalCode.Enabled=!oauthDeciding&&!exiting;
   approvalStatus.Text=!OAuthActive()?"MCP OAuth is not active. Start the server to receive requests.":!oauthFresh?"Refreshing requests / status unavailable. Decisions disabled.":rows.Length+" pending request(s). Paste the code shown in your browser.";
   if(selected==null){
    approvalDetails.Text=rows.Length==0?"Waiting for a new request. This window updates automatically.":String.Join("\r\n",rows.Select(r=>S(r,"client_name")+" | "+Remaining(r,"expires_at")+" seconds left").ToArray())+"\r\n\r\nPaste the matching browser code to review permissions.";
    if(approvalCode.Text.Trim()!=""&&oauthFresh)approvalStatus.Text="Code not found or expired. Check the browser code.";
   }else{
    string role=S(oauthData,"role");string rights=role=="write"?"Read, write index data and refresh selected projects":role=="review"?"Full management: read, write, refresh and review selected projects":"Read selected projects";
    var projects=A(oauthData,"projects");if(projects.Length==0)projects=A(oauthData,"roots");
    approvalDetails.Text="Client (self-reported): "+S(selected,"client_name")+"\r\nCallback: "+S(selected,"redirect_uri")+"\r\nOAuth scope: "+S(selected,"scope")+" | Role: "+role+" ("+rights+")\r\nExpires in: "+Remaining(selected,"expires_at")+" seconds\r\nProjects:\r\n"+String.Join("\r\n",projects.Select(x=>Convert.ToString(x)).ToArray());
   }
   var recent=A(oauthData,"recent").Select(D).OrderByDescending(r=>S(r,"request_id")==receiptId).ThenByDescending(r=>S(r,"updated_at")).Take(5);
   approvalHistory.Text=String.Join("\r\n",recent.Select(r=>S(r,"client_name")+": "+Stage(r)).ToArray());
   if(oauthDeciding)approvalStatus.Text="Recording your explicit decision...";
  }
  async void DecideApproval(bool allow){
   if(oauthDeciding||exiting)return;var selected=SelectedApproval();if(selected==null)return;
   string code=S(selected,"pairing"),id=S(selected,"request_id");
   if(MessageBox.Show(approvalForm,approvalDetails.Text+"\r\n\r\n"+(allow?"Grant this client the listed access?":"Deny this connection?"),"Confirm OAuth decision",MessageBoxButtons.YesNo,MessageBoxIcon.Question,MessageBoxDefaultButton.Button2)!=DialogResult.Yes)return;
   // The code and identity must still match after the confirmation dialog.
   selected=SelectedApproval();if(selected==null||S(selected,"request_id")!=id){RenderApproval();return;}
   oauthDeciding=true;RenderApproval();
   try{
    var result=await Task.Run(()=>Parse(Run("yakindex.mcp_control",Args(allow?"oauth-approve":"oauth-deny")+" --code "+Q(code))));
    receiptId=S(result,"request_id");oauthFresh=false;
    if(approvalForm!=null&&!approvalForm.IsDisposed){approvalCode.Clear();approvalHistory.Text=Stage(result);}
    icon.ShowBalloonTip(4000,"YakIndex MCP",allow?"Approved. Waiting for the client to exchange its authorization code.":"Connection denied.",ToolTipIcon.Info);
   }catch(Exception x){oauthFresh=false;if(approvalForm!=null&&!approvalForm.IsDisposed)MessageBox.Show(approvalForm,x.Message,"YakIndex MCP");}
   finally{oauthDeciding=false;PollOAuth();}
  }
  void ApproveMcp(){ShowApproval(true);PollOAuth();}
  void ShowApproval(bool activate){
   if(exiting)return;
   if(approvalForm!=null&&!approvalForm.IsDisposed){if(activate){approvalForm.WindowState=FormWindowState.Normal;approvalForm.Activate();approvalCode.Focus();}return;}
   var f=new Form(){Text="YakIndex - MCP connection approval",Width=740,Height=565,MinimumSize=new Size(740,565),StartPosition=FormStartPosition.CenterScreen};
   approvalForm=f;
   approvalStatus=new Label(){Left=12,Top=12,Width=690,Height=40};
   approvalCode=new TextBox(){Left=12,Top=76,Width=240,MaxLength=12,CharacterCasing=CharacterCasing.Upper};
   approvalDetails=new TextBox(){Left=12,Top=112,Width=690,Height=200,ReadOnly=true,Multiline=true,ScrollBars=ScrollBars.Vertical,Anchor=AnchorStyles.Top|AnchorStyles.Left|AnchorStyles.Right};
   approveButton=new Button(){Text="Approve",Left=12,Top=322,Width=125,Height=35,Enabled=false};
   denyButton=new Button(){Text="Deny",Left=150,Top=322,Width=125,Height=35,Enabled=false};
   approvalHistory=new TextBox(){Left=12,Top=393,Width=690,Height=110,ReadOnly=true,Multiline=true,ScrollBars=ScrollBars.Vertical,Anchor=AnchorStyles.Top|AnchorStyles.Bottom|AnchorStyles.Left|AnchorStyles.Right};
   approvalCode.TextChanged+=(a,b)=>RenderApproval();approveButton.Click+=(a,b)=>DecideApproval(true);denyButton.Click+=(a,b)=>DecideApproval(false);
   f.AcceptButton=approveButton;
   f.Controls.AddRange(new Control[]{approvalStatus,new Label(){Text="Paste the 12-character code from your browser:",Left=12,Top=55,Width=690},approvalCode,approvalDetails,approveButton,denyButton,new Label(){Text="Connection status (approval is not token exchange)",Left=12,Top=370,Width=690},approvalHistory});
   f.FormClosed+=(a,b)=>{if(approvalForm==f)approvalForm=null;};
   RenderApproval();f.Show();if(activate){f.Activate();approvalCode.Focus();}
  }
  void Configure(){try{var rows=((System.Collections.IEnumerable)Json.DeserializeObject(Run("yakindex","--db "+Q(Db)+" projects"))).Cast<object>().ToArray();if(rows==null||rows.Length==0){MessageBox.Show("Register a project first.");return;}using(var f=new Form(){Text="MCP settings",Width=560,Height=385,StartPosition=FormStartPosition.CenterScreen}){var list=new CheckedListBox(){Left=12,Top=38,Width=515,Height=190,CheckOnClick=true};var roots=A(m,"roots").Select(x=>Convert.ToString(x)).ToArray();foreach(var r in rows)list.Items.Add(S(D(r),"path"),roots.Contains(S(D(r),"id")));var role=new ComboBox(){Left=12,Top=240,Width=140,DropDownStyle=ComboBoxStyle.DropDownList};role.Items.AddRange(new[]{"Read only","Read + write + index refresh","Full management (read + write + review)"});role.Width=350;role.SelectedIndex=S(m,"role")=="review"?2:S(m,"role")=="write"?1:0;var ok=new Button(){Text="Save scope",Left=12,Top=280,Width=120,DialogResult=DialogResult.OK};var cancel=new Button(){Text="Cancel",Left=145,Top=280,DialogResult=DialogResult.Cancel};f.Controls.AddRange(new Control[]{new Label(){Text="Select allowed projects. Local HTTP only.",Left=12,Top=10,Width=510},list,role,ok,cancel});f.AcceptButton=ok;f.CancelButton=cancel;if(f.ShowDialog()!=DialogResult.OK)return;if(list.CheckedIndices.Count==0)throw new Exception("Select at least one project.");string args=Args("configure")+" --role "+new[]{"read","write","review"}[role.SelectedIndex];foreach(int i in list.CheckedIndices)args+=" --root "+Q(S(D(rows[i]),"id"));m=Parse(Run("yakindex.mcp_control",args));Update();}}catch(Exception x){Log(x.Message);MessageBox.Show(x.Message,"YakIndex MCP");}}
  protected override void ExitThreadCore(){oauthTimer.Stop();oauthTimer.Dispose();if(approvalForm!=null)approvalForm.Close();timer.Stop();icon.Visible=false;icon.Dispose();menu.Dispose();brand.Dispose();timer.Dispose();base.ExitThreadCore();}
 }
}
