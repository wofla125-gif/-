"""Single native API settings window; owned dummy values and local server only."""
import json,subprocess,sys,os,socket,time,urllib.request
from pathlib import Path
import pytest
from test_launcher_input import encoded
ROOT=Path(__file__).resolve().parents[1]
pytestmark=pytest.mark.skipif(sys.platform!='win32',reason='Windows forms')

def drive(action='start',screenshot=None):
    capture=''
    if screenshot:
        capture="$qaBitmap=New-Object System.Drawing.Bitmap($qaWindow.Width,$qaWindow.Height);$qaWindow.DrawToBitmap($qaBitmap,[System.Drawing.Rectangle]::new(0,0,$qaWindow.Width,$qaWindow.Height));$qaBitmap.Save('"+str(screenshot).replace("'","''")+"');$qaBitmap.Dispose()"
    return r"""
Add-Type -AssemblyName System.Windows.Forms
$global:taskHandled=$false
$qaTimer=New-Object System.Windows.Forms.Timer
$qaTimer.Interval=30
$qaTimer.Add_Tick({
 try {
 foreach($qaWindow in @([System.Windows.Forms.Application]::OpenForms)) {
  $qaMap=$qaWindow.Controls.Find('vworld-key',$true)
  $qaLaw=$qaWindow.Controls.Find('law-oc',$true)
  if($qaMap.Length -ne 1 -or $qaLaw.Length -ne 1 -or $global:taskHandled){continue}
  $global:taskHandled=$true;$qaWindow.Opacity=0;$qaWindow.ShowInTaskbar=$false
  $qaMap[0].Text='';$qaMap[0].Paste('DUMMY_MAP_COMBINED')
  $qaLaw[0].Text='';$qaLaw[0].Paste('DUMMY_LAW_COMBINED')
  $qaMasked=$qaMap[0].UseSystemPasswordChar -and $qaLaw[0].UseSystemPasswordChar
  __CAPTURE__
  $qaBlocked=$false
  if('__ACTION__' -eq 'clear-law'){$qaWindow.Controls.Find('clear-law-oc',$true)[0].PerformClick()}
  if('__ACTION__' -eq 'clear-map'){$qaWindow.Controls.Find('clear-vworld-key',$true)[0].PerformClick()}
  if('__ACTION__' -eq 'edit'){$qaMap[0].Text='DUMMY_MAP_EDITED';$qaLaw[0].Text='DUMMY_LAW_EDITED'}
  if('__ACTION__' -eq 'reveal'){
    $qaWindow.Controls.Find('show-api-values',$true)[0].Checked=$true
    if($qaMap[0].UseSystemPasswordChar -or $qaLaw[0].UseSystemPasswordChar){throw 'Reveal failed'}
    $qaWindow.Controls.Find('show-api-values',$true)[0].Checked=$false
  }
  if('__ACTION__' -eq 'invalid'){
    $qaLaw[0].Text='invalid value';$qaWindow.AcceptButton.PerformClick()
    $qaBlocked=($qaWindow.DialogResult -eq 'None' -and [bool]$qaWindow.Controls.Find('api-validation',$true)[0].Text)
    $qaLaw[0].Text='DUMMY_LAW_COMBINED'
  }
  [Console]::Out.WriteLine('MASKED='+$qaMasked+';BLOCKED='+$qaBlocked)
  if('__ACTION__' -eq 'cancel'){$qaWindow.CancelButton.PerformClick()}
  elseif('__ACTION__' -eq 'skip'){$qaWindow.Controls.Find('start-without-key',$true)[0].PerformClick()}
  else{$qaWindow.AcceptButton.PerformClick()}
 }
} catch { [Console]::Error.WriteLine('QA_CALLBACK_FAILED'); foreach($qaBrokenWindow in @([System.Windows.Forms.Application]::OpenForms)) { $qaBrokenWindow.Close() } }
})
$qaTimer.Start()
""".replace('__ACTION__',action).replace('__CAPTURE__',capture)

@pytest.mark.parametrize('action,map_present,law_present,cancelled',[
 ('start',True,True,False),('clear-law',True,False,False),('clear-map',False,True,False),
 ('edit',True,True,False),('reveal',True,True,False),('invalid',True,True,False),
 ('skip',False,False,False),('cancel',False,False,True)])
def test_combined_controls(action,map_present,law_present,cancelled,tmp_path):
    script=drive(action)+r"""
$taskTokens=$null;$taskErrors=$null
$taskAst=[System.Management.Automation.Language.Parser]::ParseFile((Join-Path (Get-Location) 'launch.ps1'),[ref]$taskTokens,[ref]$taskErrors)
$taskFunction=$taskAst.Find({param($n)$n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Show-APIConfigurationDialog'},$true)
Invoke-Expression ($taskFunction.Extent.Text.Replace("    `$taskForm.StartPosition = 'CenterScreen'","    `$taskForm.Opacity=0; `$taskForm.ShowInTaskbar=`$false; `$taskForm.StartPosition = 'CenterScreen'"))
try {
 $taskResult=Show-APIConfigurationDialog -Address 'http://127.0.0.1:8765'
 [Console]::Out.WriteLine('RESULT='+(@{cancelled=$taskResult.Cancelled;map=[bool]$taskResult.MapKey;law=[bool]$taskResult.LawOC;edited=($taskResult.MapKey -eq 'DUMMY_MAP_EDITED' -and $taskResult.LawOC -eq 'DUMMY_LAW_EDITED')}|ConvertTo-Json -Compress))
} finally {$qaTimer.Stop();$qaTimer.Dispose()}
"""
    r=subprocess.run(encoded(script),cwd=ROOT,capture_output=True,timeout=15)
    assert r.returncode==0,r.stderr.decode(errors='replace')
    lines=r.stdout.decode('utf-8',errors='replace').splitlines()
    result=json.loads(next(x.split('=',1)[1] for x in lines if x.startswith('RESULT=')))
    assert result=={'cancelled':cancelled,'map':map_present,'law':law_present,'edited':action=='edit'}
    assert 'MASKED=True;BLOCKED='+str(action=='invalid') in lines
    assert b'DUMMY_' not in r.stdout+r.stderr

@pytest.mark.parametrize('entry',['시작.cmd','법규연결시작.cmd'])
def test_both_entries_use_single_window_and_send_both_values(entry,tmp_path):
    with socket.socket() as probe:probe.bind(('127.0.0.1',0));port=probe.getsockname()[1]
    env=os.environ.copy();env.update(LOCALAPPDATA=str(tmp_path),SITE_APP_DB=str(tmp_path/'p.db'),VWORLD_API_KEY='',KOREAN_LAW_MCP_API_KEY='',OPENAI_API_KEY='',SITE_AI_ENABLED='0',LAW_API_OC='')
    # CMD dispatch and -ConfigureLaw alias are checked, but the injected driver
    # invokes the same launch target in-process so it can exercise native fields.
    cmd=(ROOT/entry).read_text(encoding='utf-8');assert 'launch.ps1' in cmd if entry=='시작.cmd' else '-ConfigureLaw' in cmd
    option='-ConfigureLaw' if entry=='법규연결시작.cmd' else ''
    script=drive()+f"\n& (Join-Path (Get-Location) 'launch.ps1') {option} -NoBrowser -Port {port}\n"
    proc=subprocess.Popen(encoded(script),cwd=ROOT,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        deadline=time.monotonic()+20;status=None
        while time.monotonic()<deadline:
            if proc.poll() is not None:break
            try:
                with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/status',timeout=.5) as response:status=json.load(response)
                break
            except OSError:time.sleep(.1)
        assert status and status['provider_configured'] and status['law_mcp_user_key_configured']
        assert 'DUMMY_' not in json.dumps(status)
    finally:
        if proc.poll() is None:subprocess.run(['taskkill','/PID',str(proc.pid),'/T','/F'],capture_output=True,timeout=10)
        out,err=proc.communicate(timeout=10)
        assert b'DUMMY_' not in out+err
        assert out.count(b'MASKED=True')==1
    assert all(b'DUMMY_' not in p.read_bytes() for p in tmp_path.iterdir() if p.is_file())
