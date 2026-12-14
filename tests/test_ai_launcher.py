"""Windows AI launch input with dummy credentials; never a paid model request."""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest
from test_launcher_input import encoded

ROOT=Path(__file__).resolve().parents[1]
pytestmark=pytest.mark.skipif(sys.platform!='win32',reason='Native Windows masked input')


def driver(action):
    return r'''
Add-Type -AssemblyName System.Windows.Forms
$taskTimer=New-Object System.Windows.Forms.Timer
$taskTimer.Interval=20
$global:taskAIReceipt=$null
$taskTimer.Add_Tick({
 foreach($taskWindow in @([System.Windows.Forms.Application]::OpenForms)) {
  if ($taskWindow.Controls.Find('law-oc',$true).Length -eq 1) { $taskWindow.Opacity=0; $taskWindow.ShowInTaskbar=$false; $taskWindow.AcceptButton.PerformClick(); continue }
  $taskFields=$taskWindow.Controls.Find('openai-key',$true)
  if($taskFields.Length -eq 1 -and -not $global:taskAIReceipt) {
   $taskWindow.Opacity=0;$taskWindow.ShowInTaskbar=$false
   $taskFields[0].Paste('DUMMY_AI_PASTE_CANARY')
   $taskWindow.Controls.Find('ai-model',$true)[0].Text='test-only-model'
   $global:taskAIReceipt=@{mask=$taskFields[0].UseSystemPasswordChar;paste_matches=($taskFields[0].Text -eq 'DUMMY_AI_PASTE_CANARY')}
   [Console]::Out.WriteLine('RECEIPT='+($global:taskAIReceipt|ConvertTo-Json -Compress))
   $taskWindow.Controls.Find('__ACTION__',$true)[0].PerformClick()
  }
 }
})
$taskTimer.Start()
'''.replace('__ACTION__',action).replace("$taskWindow.Controls.Find('accept-ai',$true)[0].PerformClick()",'$taskWindow.AcceptButton.PerformClick()')


@pytest.mark.parametrize('action,enabled,cancelled',[('start-with-ai',True,False),('accept-ai',True,False),('start-without-ai',False,False),('cancel-ai',False,True)])
def test_ai_masked_paste_start_skip_cancel(action,enabled,cancelled):
    script=driver(action)+r'''
$taskTokens=$null;$taskErrors=$null
$taskAst=[System.Management.Automation.Language.Parser]::ParseFile((Join-Path (Get-Location) 'launch.ps1'),[ref]$taskTokens,[ref]$taskErrors)
$taskFunction=$taskAst.Find({param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Show-AIConfigurationDialog'},$true)
Invoke-Expression $taskFunction.Extent.Text
try {
 $taskResult=Show-AIConfigurationDialog
 [Console]::Out.WriteLine('RESULT='+(@{enabled=$taskResult.Enabled;cancelled=$taskResult.Cancelled;has_key=[bool]$taskResult.Key;model=$taskResult.Model;effort=$taskResult.Effort}|ConvertTo-Json -Compress))
} finally {$taskTimer.Stop();$taskTimer.Dispose()}
'''
    r=subprocess.run(encoded(script),cwd=ROOT,capture_output=True,timeout=15)
    assert r.returncode==0,r.stderr.decode(errors='replace')
    lines=r.stdout.decode('utf-8',errors='replace').splitlines()
    receipt=json.loads(next(x.split('=',1)[1] for x in lines if x.startswith('RECEIPT=')))
    result=json.loads(next(x.split('=',1)[1] for x in lines if x.startswith('RESULT=')))
    assert receipt=={'mask':True,'paste_matches':True}
    assert result=={'enabled':enabled,'cancelled':cancelled,'has_key':enabled,'model':'test-only-model' if enabled else '', 'effort':'high'}
    assert b'DUMMY_AI_PASTE_CANARY' not in r.stdout+r.stderr


@pytest.mark.parametrize('ai_enabled',[True,False])
def test_dummy_ai_settings_reach_app_without_model_call_or_key_storage(tmp_path,ai_enabled):
    with socket.socket() as s:s.bind(('127.0.0.1',0));port=s.getsockname()[1]
    env=os.environ.copy();env.update(LOCALAPPDATA=str(tmp_path),SITE_APP_DB=str(tmp_path/'p.db'),VWORLD_API_KEY='DUMMY_MAP_SKIP_DIALOG',OPENAI_API_KEY='DUMMY_INHERITED_AI',SITE_AI_ENABLED='1',SITE_AI_HEIGHT_RESEARCH_ENABLED='1',SITE_AI_MODEL='test-inherited-model',LAW_API_OC='')
    option='-ConfigureAI' if ai_enabled else ''
    script=driver('start-with-ai')+f"\n& (Join-Path (Get-Location) 'launch.ps1') {option} -NoBrowser -Port {port}\n"
    proc=subprocess.Popen(encoded(script),cwd=ROOT,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        deadline=time.monotonic()+20;status=None
        while time.monotonic()<deadline:
            if proc.poll() is not None:break
            try:
                with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/ai/status',timeout=.5) as r:status=json.load(r)
                break
            except OSError:time.sleep(.1)
        assert status and status['configured']==ai_enabled
        if ai_enabled:assert status['model']=='test-only-model'
        assert not status['live_call_verified']
        assert 'DUMMY_AI_PASTE_CANARY' not in json.dumps(status)
    finally:
        if proc.poll() is None:subprocess.run(['taskkill','/PID',str(proc.pid),'/T','/F'],capture_output=True,timeout=10)
        out,err=proc.communicate(timeout=10)
        assert b'DUMMY_AI_PASTE_CANARY' not in out+err
    assert all(b'DUMMY_AI_PASTE_CANARY' not in p.read_bytes() for p in tmp_path.iterdir() if p.is_file())


def test_gpt_settings_dpapi_roundtrip_cancel_skip_delete_preserves_map_store(tmp_path):
    # Extract functions only: this cannot connect to or alter the user's server.
    script = r'''
$taskTokens=$null;$taskErrors=$null
$taskAst=[System.Management.Automation.Language.Parser]::ParseFile((Join-Path (Get-Location) 'launch.ps1'),[ref]$taskTokens,[ref]$taskErrors)
foreach($taskName in @('Read-RememberedAISettings','Write-RememberedAISettings','Show-AIConfigurationDialog')) {
 $taskFunction=$taskAst.Find({param($n)$n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $taskName},$true)
 Invoke-Expression $taskFunction.Extent.Text
}
$taskPath=Join-Path $env:LOCALAPPDATA 'SitePlanningWorkspace/ai-settings.dpapi'
Write-RememberedAISettings $taskPath ([PSCustomObject]@{Remember=$true;Key='DUMMY_DPAPI_GPT';Model='test-only-model';Effort='xhigh'})
$taskBefore=[Convert]::ToBase64String([IO.File]::ReadAllBytes($taskPath))
if([Text.Encoding]::UTF8.GetString([IO.File]::ReadAllBytes($taskPath)) -match 'DUMMY_' -or [Text.Encoding]::Unicode.GetString([IO.File]::ReadAllBytes($taskPath)) -match 'DUMMY_'){throw 'Plaintext storage'}
$taskSaved=Read-RememberedAISettings $taskPath
if($taskSaved.Key -ne 'DUMMY_DPAPI_GPT' -or $taskSaved.Model -ne 'test-only-model' -or $taskSaved.Effort -ne 'xhigh'){throw 'DPAPI roundtrip mismatch'}
$global:taskTestAction='cancel-ai'
$global:taskSeen=$false
$taskTimer=New-Object System.Windows.Forms.Timer
$taskTimer.Interval=20
$taskTimer.Add_Tick({
 foreach($taskWindow in @([System.Windows.Forms.Application]::OpenForms)) {
  if($taskWindow.Controls.Find('openai-key',$true).Length -ne 1 -or $global:taskSeen){continue}
  $global:taskSeen=$true;$taskWindow.Opacity=0;$taskWindow.ShowInTaskbar=$false
  if($taskWindow.Controls.Find('openai-key',$true)[0].Text -ne 'DUMMY_DPAPI_GPT'){throw 'Prefill missing'}
  if(-not $taskWindow.Controls.Find('remember-ai-settings',$true)[0].Checked){throw 'Remember missing'}
  $taskNotice=$taskWindow.Controls.Find('ai-transmission-notice',$true)[0].Text
  if($taskNotice -notmatch '법규 조회' -or $taskNotice -notmatch 'OpenAI' -or $taskNotice -notmatch '요금'){throw 'Notice missing'}
  if($global:taskTestAction -eq 'forget'){
   $taskWindow.Controls.Find('forget-ai-settings',$true)[0].PerformClick()
   $taskWindow.Controls.Find('start-without-ai',$true)[0].PerformClick()
  }else{$taskWindow.Controls.Find($global:taskTestAction,$true)[0].PerformClick()}
 }
})
$taskTimer.Start()
try {
 foreach($taskAction in @('cancel-ai','start-without-ai','forget')){
  $global:taskTestAction=$taskAction;$global:taskSeen=$false
  $taskResult=Show-AIConfigurationDialog -Key $taskSaved.Key -Model $taskSaved.Model -Effort $taskSaved.Effort -Remember $true
  if($taskResult.SaveChanges){Write-RememberedAISettings $taskPath $taskResult}
  if($taskAction -ne 'forget' -and [Convert]::ToBase64String([IO.File]::ReadAllBytes($taskPath)) -ne $taskBefore){throw 'Cancel/skip changed saved bytes'}
 }
 if([IO.File]::Exists($taskPath)){throw 'Forget failed'}
 [Console]::Out.WriteLine('DPAPI_ROUNDTRIP_OK')
}finally{$taskTimer.Stop();$taskTimer.Dispose()}
'''
    # Forms must be loaded before constructing the timer.
    script='Add-Type -AssemblyName System.Windows.Forms\n'+script
    store=tmp_path/'SitePlanningWorkspace';store.mkdir()
    sentinel=store/'api-keys.dpapi';sentinel.write_bytes(b'MAP_LAW_UNTOUCHED')
    result=subprocess.run(encoded(script),cwd=ROOT,env={**os.environ,'LOCALAPPDATA':str(tmp_path)},capture_output=True,timeout=20)
    assert result.returncode==0,result.stderr.decode(errors='replace')
    assert b'DPAPI_ROUNDTRIP_OK' in result.stdout
    assert b'DUMMY_' not in result.stdout+result.stderr
    assert sentinel.read_bytes()==b'MAP_LAW_UNTOUCHED'


