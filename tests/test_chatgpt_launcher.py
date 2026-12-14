"""Launcher provider boundaries, without credentials, a model request, or live servers."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from test_launcher_input import encoded

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(sys.platform != 'win32', reason='Windows PowerShell launcher')


def isolated_launcher(tmp_path):
    source = (ROOT / 'launch.ps1').read_text(encoding='utf-8-sig')
    # Execute real provider/restore control flow with owned settings and an
    # environment receipt in place of server startup. No model/login is invoked.
    source = source.replace('& $taskPython @taskArguments', r'''
    $receipt = @{}
    foreach ($name in @('SITE_HEIGHT_PROVIDER','SITE_AI_HEIGHT_RESEARCH_ENABLED',
        'SITE_AI_ENABLED','OPENAI_API_KEY','SITE_AI_MODEL','SITE_AI_REASONING')) {
        $receipt[$name] = [Environment]::GetEnvironmentVariable($name)
    }
    [IO.File]::WriteAllText((Join-Path $PSScriptRoot 'during.json'), ($receipt | ConvertTo-Json -Compress))
    $global:LASTEXITCODE = 0
''')
    # Dialog/store functions are replaced through AST boundaries, not by calling
    # or reading a real DPAPI store. Any subscription access to API AI fails.
    launcher = tmp_path / 'launch.ps1'
    launcher.write_text(source, encoding='utf-8-sig')
    (tmp_path / 'start.ps1').write_text('param($Port,[switch]$CheckOnly)\n$global:LASTEXITCODE=0', encoding='utf-8-sig')
    return launcher


@pytest.mark.parametrize('mode', ['subscription', 'ordinary', 'api', 'offline'])
def test_provider_environment_and_restore_are_isolated(tmp_path, mode):
    launcher = isolated_launcher(tmp_path)
    script = r'''
$tokens=$null;$errors=$null
$ast=[System.Management.Automation.Language.Parser]::ParseFile('__PATH__',[ref]$tokens,[ref]$errors)
if($errors.Count){throw 'Launcher parse error'}
$source=[IO.File]::ReadAllText('__PATH__')
$replacements=@{
 'Read-RememberedKeys'='function Read-RememberedKeys { return }';
 'Show-APIConfigurationDialog'="function Show-APIConfigurationDialog { return [PSCustomObject]@{Cancelled=`$false;SaveChanges=`$false;MapKey='';LawOC=''} }";
 'Read-RememberedAISettings'='function Read-RememberedAISettings { __READ_AI__ }';
 'Show-AIConfigurationDialog'='function Show-AIConfigurationDialog { __SHOW_AI__ }'
}
$definitions=$ast.FindAll({param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst]},$true)
foreach($definition in @($definitions | Sort-Object {$_.Extent.StartOffset} -Descending)) {
 if($replacements.ContainsKey($definition.Name)){
  $source=$source.Remove($definition.Extent.StartOffset,$definition.Extent.EndOffset-$definition.Extent.StartOffset).Insert($definition.Extent.StartOffset,$replacements[$definition.Name])
 }
}
[IO.File]::WriteAllText('__PATH__',$source,[Text.UTF8Encoding]::new($true))
function Invoke-RestMethod { throw 'Owned test does not query any server' }
& '__PATH__' -NoBrowser __FLAGS__
if($LASTEXITCODE -ne 0){throw 'Launcher failed'}
$after=@{}
foreach($name in @('SITE_HEIGHT_PROVIDER','SITE_AI_HEIGHT_RESEARCH_ENABLED','SITE_AI_ENABLED','OPENAI_API_KEY','SITE_AI_MODEL','SITE_AI_REASONING')){
 $after[$name]=[Environment]::GetEnvironmentVariable($name)
}
[Console]::Out.WriteLine('AFTER='+($after | ConvertTo-Json -Compress))
'''.replace('__PATH__', str(launcher).replace("'", "''"))
    flags = {'subscription': '-ChatGPTSubscription', 'ordinary': '', 'api': '-ConfigureAI', 'offline': '-Offline'}[mode]
    script = script.replace('__FLAGS__', flags)
    script = script.replace('__READ_AI__', 'return' if mode == 'api' else "throw ''Unexpected AI API store access''")
    script = script.replace('__SHOW_AI__', "return [PSCustomObject]@{Cancelled=$false;SaveChanges=$false;Enabled=$true;Key=''DUMMY_EXPLICIT_API'';Model=''test-model'';Effort=''high''}" if mode == 'api' else "throw ''Unexpected AI API dialog''")
    prior = {'SITE_HEIGHT_PROVIDER': 'inherited-provider', 'SITE_AI_HEIGHT_RESEARCH_ENABLED': 'inherited-research',
             'SITE_AI_ENABLED': 'inherited-ai', 'OPENAI_API_KEY': 'DUMMY_INHERITED_API',
             'SITE_AI_MODEL': 'inherited-model', 'SITE_AI_REASONING': 'xhigh'}
    env = {**os.environ, **prior, 'LOCALAPPDATA': str(tmp_path / 'owned-settings')}
    result = subprocess.run(encoded(script), cwd=ROOT, env=env, capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr.decode(errors='replace')
    during = json.loads((tmp_path / 'during.json').read_text(encoding='utf-8-sig'))
    if mode == 'subscription':
        assert during == {'SITE_HEIGHT_PROVIDER': 'chatgpt', 'SITE_AI_HEIGHT_RESEARCH_ENABLED': '1',
                          'SITE_AI_ENABLED': '0', 'OPENAI_API_KEY': None, 'SITE_AI_MODEL': None,
                          'SITE_AI_REASONING': None}
    elif mode == 'api':
        assert during == {'SITE_HEIGHT_PROVIDER': 'openai', 'SITE_AI_HEIGHT_RESEARCH_ENABLED': '1',
                          'SITE_AI_ENABLED': '1', 'OPENAI_API_KEY': 'DUMMY_EXPLICIT_API',
                          'SITE_AI_MODEL': 'test-model', 'SITE_AI_REASONING': 'high'}
    else:
        assert during['SITE_HEIGHT_PROVIDER'] is None
        assert during['SITE_AI_HEIGHT_RESEARCH_ENABLED'] == during['SITE_AI_ENABLED'] == '0'
    after_line = next(line for line in result.stdout.decode('utf-8-sig').splitlines() if line.startswith('AFTER='))
    assert json.loads(after_line.split('=', 1)[1]) == prior
    assert not (tmp_path / 'owned-settings').exists()


@pytest.mark.parametrize('flags', [('-ChatGPTSubscription', '-ConfigureAI'), ('-ChatGPTSubscription', '-Offline')])
def test_conflicting_subscription_modes_exit_before_settings_or_network(tmp_path, flags):
    launcher = isolated_launcher(tmp_path)
    result = subprocess.run(['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(launcher), *flags],
                            env={**os.environ, 'LOCALAPPDATA': str(tmp_path / 'owned-settings')},
                            capture_output=True, timeout=10)
    assert result.returncode == 2
    assert not (tmp_path / 'during.json').exists()
    assert not (tmp_path / 'owned-settings').exists()


def test_double_click_entry_uses_subscription_and_keeps_api_mode_explicit():
    entry = (ROOT / 'AI시작.cmd').read_text(encoding='utf-8-sig')
    assert '-ChatGPTSubscription' in entry and '-ConfigureAI' not in entry
    guide = (ROOT / '사용안내.md').read_text(encoding='utf-8-sig')
    assert 'codex login' in guide
    assert '시작.cmd -ConfigureAI' in guide
