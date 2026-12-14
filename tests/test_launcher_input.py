"""Real Windows input controls and launcher process boundary, with dummy keys only."""
import base64
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

ROOT=Path(__file__).resolve().parents[1]
pytestmark=pytest.mark.skipif(sys.platform!='win32',reason='Windows launcher and native key dialog')


def encoded(script):
    return ['powershell.exe','-NoProfile','-STA','-ExecutionPolicy','Bypass','-EncodedCommand',
            base64.b64encode(script.encode('utf-16-le')).decode()]


def dialog_driver(action='start-with-key',value='DUMMY_PASTE_CANARY'):
    # TextBox.Paste(string) exercises the native edit control without reading or
    # overwriting the user's clipboard. No real credential enters a test.
    return r'''
Add-Type -AssemblyName System.Windows.Forms
$global:taskPasteReceipt = $null
$taskTimer = New-Object System.Windows.Forms.Timer
$taskTimer.Interval = 20
$taskTimer.Add_Tick({
    foreach ($taskWindow in @([System.Windows.Forms.Application]::OpenForms)) {
        $taskField = $taskWindow.Controls.Find('vworld-key', $true)
        if ($taskField.Length -eq 1 -and -not $global:taskPasteReceipt) {
            $taskWindow.Opacity = 0
            $taskWindow.ShowInTaskbar = $false
            $taskField[0].Paste('__VALUE__')
            $global:taskPasteReceipt = [PSCustomObject]@{
                mask = $taskField[0].UseSystemPasswordChar
                shortcuts = $taskField[0].ShortcutsEnabled
                paste_matches = ($taskField[0].Text -eq '__VALUE__')
            }
            [Console]::Out.WriteLine('PASTE_RECEIPT=' + ($global:taskPasteReceipt | ConvertTo-Json -Compress))
            $taskWindow.Controls.Find('__ACTION__', $true)[0].PerformClick()
        }
    }
})
$taskTimer.Start()
'''.replace('__VALUE__',value.replace("'","''")).replace('__ACTION__',action)


@pytest.mark.parametrize('action,expected_cancel,expected_key',[
    ('start-with-key',False,True),('start-without-key',False,False),('cancel-start',True,False)])
def test_native_masked_paste_and_explicit_start_skip_cancel(action,expected_cancel,expected_key):
    script=dialog_driver(action)+r'''
$taskTokens=$null; $taskErrors=$null
$taskAst=[System.Management.Automation.Language.Parser]::ParseFile((Join-Path (Get-Location) 'launch.ps1'),[ref]$taskTokens,[ref]$taskErrors)
$taskFunction=$taskAst.Find({param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Show-APIConfigurationDialog'},$true)
Invoke-Expression $taskFunction.Extent.Text
try {
    $taskResult=Show-APIConfigurationDialog -Address 'http://127.0.0.1:8765'
    [Console]::Out.WriteLine('RESULT=' + (@{cancelled=$taskResult.Cancelled;has_key=([bool]$taskResult.MapKey)} | ConvertTo-Json -Compress))
} finally { $taskTimer.Stop(); $taskTimer.Dispose() }
'''
    result=subprocess.run(encoded(script),cwd=ROOT,capture_output=True,timeout=15)
    output=result.stdout.decode('utf-8',errors='replace')
    assert result.returncode==0, result.stderr.decode(errors='replace')
    receipt=json.loads(next(line.split('=',1)[1] for line in output.splitlines() if line.startswith('PASTE_RECEIPT=')))
    actual=json.loads(next(line.split('=',1)[1] for line in output.splitlines() if line.startswith('RESULT=')))
    assert receipt=={'mask':True,'shortcuts':True,'paste_matches':True}
    assert actual=={'cancelled':expected_cancel,'has_key':expected_key}
    assert b'DUMMY_PASTE_CANARY' not in result.stdout+result.stderr


def test_pasted_dummy_key_reaches_real_server_without_console_echo_or_storage(tmp_path):
    with socket.socket() as probe:probe.bind(('127.0.0.1',0));port=probe.getsockname()[1]
    env=os.environ.copy();env.update(LOCALAPPDATA=str(tmp_path),SITE_APP_DB=str(tmp_path/'paste.db'),VWORLD_API_KEY='',LAW_API_OC='',OPENAI_API_KEY='',SITE_AI_ENABLED='0')
    script=dialog_driver()+f"\n& (Join-Path (Get-Location) 'launch.ps1') -NoBrowser -Port {port}\n"
    proc=subprocess.Popen(encoded(script),cwd=ROOT,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                          creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        deadline=time.monotonic()+20;status=None
        while time.monotonic()<deadline:
            if proc.poll() is not None:break
            try:
                with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/status',timeout=.5) as response:status=json.load(response)
                break
            except OSError:time.sleep(.1)
        assert status and status['provider_configured'] is True
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/projects',timeout=1) as response:assert json.load(response)==[]
    finally:
        if proc.poll() is None:subprocess.run(['taskkill','/PID',str(proc.pid),'/T','/F'],capture_output=True,timeout=10)
        stdout,stderr=proc.communicate(timeout=10)
        assert b'DUMMY_PASTE_CANARY' not in stdout+stderr
    assert b'PASTE_RECEIPT=' in stdout
    assert all(b'DUMMY_PASTE_CANARY' not in p.read_bytes() for p in tmp_path.iterdir() if p.is_file())


def test_cmd_check_keeps_result_visible_and_preserves_success_code():
    # The user's real 8765 server must remain running during regression checks.
    with socket.socket() as candidate:
        candidate.bind(('127.0.0.1',0));port=candidate.getsockname()[1]
    result=subprocess.run(['cmd.exe','/d','/c',f'시작.cmd -CheckOnly -Port {port}'],cwd=ROOT,input=b'\r\n',capture_output=True,timeout=15)
    assert result.returncode==0
    text=result.stdout.decode('utf-8',errors='replace')
    assert '실행 준비 확인 완료' in text and '앱 실행이 종료되었습니다' in text


def test_cmd_owned_port_error_keeps_diagnostic_and_preserves_owner():
    with socket.socket() as owner:
        owner.bind(('127.0.0.1',0));owner.listen();port=owner.getsockname()[1]
        result=subprocess.run(['cmd.exe','/d','/c',f'시작.cmd -CheckOnly -Port {port}'],cwd=ROOT,input=b'\r\n',capture_output=True,timeout=15)
        assert result.returncode==2
        text=result.stdout.decode('utf-8',errors='replace')
        assert '종료 코드: 2' in text and '위에 표시된 안내' in text
        with socket.create_connection(('127.0.0.1',port),timeout=1):pass
