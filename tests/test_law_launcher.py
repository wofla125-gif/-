"""Optional law OC input uses a masked native control and process memory only."""
import json,subprocess,sys,os,socket,time,urllib.request
from pathlib import Path
import pytest
from test_launcher_input import encoded,dialog_driver
ROOT=Path(__file__).resolve().parents[1]
pytestmark=pytest.mark.skipif(sys.platform!='win32',reason='Windows input')

@pytest.mark.parametrize('action,cancelled,has_key',[('start-with-key',False,True),('start-without-key',False,False),('cancel-start',True,False)])
def test_law_oc_masked_paste_start_shared_cancel(action,cancelled,has_key):
    script=dialog_driver(action).replace("'vworld-key'","'law-oc'")+r'''
$taskTokens=$null;$taskErrors=$null
$taskAst=[System.Management.Automation.Language.Parser]::ParseFile((Join-Path (Get-Location) 'launch.ps1'),[ref]$taskTokens,[ref]$taskErrors)
$taskFunction=$taskAst.Find({param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Show-APIConfigurationDialog'},$true)
Invoke-Expression $taskFunction.Extent.Text
try {
 $taskResult=Show-APIConfigurationDialog -Address 'http://127.0.0.1:8765'
 [Console]::Out.WriteLine('RESULT='+(@{cancelled=$taskResult.Cancelled;has_key=[bool]$taskResult.LawOC}|ConvertTo-Json -Compress))
} finally {$taskTimer.Stop();$taskTimer.Dispose()}
'''
    r=subprocess.run(encoded(script),cwd=ROOT,capture_output=True,timeout=15)
    assert r.returncode==0,r.stderr.decode(errors='replace')
    lines=r.stdout.decode('utf-8',errors='replace').splitlines()
    result=json.loads(next(x.split('=',1)[1] for x in lines if x.startswith('RESULT=')))
    paste=json.loads(next(x.split('=',1)[1] for x in lines if x.startswith('PASTE_RECEIPT=')))
    assert result=={'cancelled':cancelled,'has_key':has_key}
    assert paste=={'mask':True,'shortcuts':True,'paste_matches':True}
    assert b'DUMMY_PASTE_CANARY' not in r.stdout+r.stderr


def test_oc_reaches_owned_server_without_echo_storage_or_live_call(tmp_path):
    with socket.socket() as probe:probe.bind(('127.0.0.1',0));port=probe.getsockname()[1]
    env=os.environ.copy();env.update(SITE_APP_DB=str(tmp_path/'p.db'),VWORLD_API_KEY='DUMMY_MAP_SKIP_DIALOG',KOREAN_LAW_MCP_API_KEY='',SITE_AI_ENABLED='0',LAW_API_OC='')
    script=dialog_driver().replace("'vworld-key'","'law-oc'")+f"\n& (Join-Path (Get-Location) 'launch.ps1') -ConfigureLaw -NoBrowser -Port {port}\n"
    proc=subprocess.Popen(encoded(script),cwd=ROOT,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        deadline=time.monotonic()+20;status=None
        while time.monotonic()<deadline:
            if proc.poll() is not None:break
            try:
                with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/status',timeout=.5) as response:status=json.load(response)
                break
            except OSError:time.sleep(.1)
        assert status and status['law_mcp_user_key_configured'] and status['law_collection_transport']=='KOREAN_LAW_MCP'
        assert status['law_mcp_version']=='4.15.21' and 'DUMMY_PASTE_CANARY' not in json.dumps(status)
    finally:
        if proc.poll() is None:subprocess.run(['taskkill','/PID',str(proc.pid),'/T','/F'],capture_output=True,timeout=10)
        out,err=proc.communicate(timeout=10)
        assert b'DUMMY_PASTE_CANARY' not in out+err
    assert all(b'DUMMY_PASTE_CANARY' not in p.read_bytes() for p in tmp_path.iterdir() if p.is_file())
