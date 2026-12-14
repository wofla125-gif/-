import json
import subprocess

import pytest

from app import codex_height, height_research
from tests.test_height_research import LEAD, URL, WHEN
from tests.test_legal_resolution import sheet


def events(findings, *, items=(), complete=True):
    rows = [{'type':'item.completed','item':item} for item in items]
    rows.append({'type':'item.completed','item':{'type':'agent_message','text':json.dumps({'leads':findings})}})
    if complete:
        rows.append({'type':'turn.completed'})
    return b'\n'.join(json.dumps(event).encode() for event in rows)


def search(*urls):
    return {'type':'web_search','results':[{'type':'text_result','url':u,'title':'공식 고시'} for u in urls]}


def test_cli_event_provenance_and_canonical_eum_reference():
    result=events([LEAD,dict(LEAD,url='https://www.seoul.go.kr/not-returned')],items=[
        search(URL.replace('seq=', 'mobile_yn=&seq=')+'&zonenm=')])
    status,rows=codex_height._events(result,0,WHEN)
    assert status=='CITED_LEADS' and rows==[LEAD]


def test_failed_open_or_model_only_link_never_counts_as_a_citation():
    failed_open=dict(type='web_search',action={'type':'open_page','url':URL},
                     results=[{'type':'text_result','url':URL,'title':'Internal Error'}])
    assert codex_height._events(events([LEAD],items=[failed_open]),0,WHEN)==('NO_CITED_LEADS',[])
    assert codex_height._events(events([LEAD]),0,WHEN)==('SEARCH_FAILED',[])
    assert codex_height._events(events([LEAD],items=[search(URL)],complete=False),0,WHEN)==('SEARCH_FAILED',[])


def test_provider_uses_only_chatgpt_without_api_key(monkeypatch):
    monkeypatch.setenv('SITE_HEIGHT_PROVIDER','chatgpt')
    monkeypatch.setenv('SITE_AI_HEIGHT_RESEARCH_ENABLED','1')
    monkeypatch.setenv('OPENAI_API_KEY','fake-secret')
    monkeypatch.setenv('CODEX_ACCESS_TOKEN','fake-token')
    monkeypatch.setenv('VWORLD_API_KEY','fake-map-key')
    monkeypatch.setattr(height_research,'OpenAIPlanner',lambda:pytest.fail('API provider used'))
    monkeypatch.setattr(codex_height,'_binary',lambda:'codex.exe')
    calls=[]
    def run(binary,args,*,env,cwd,prompt,timeout):
        calls.append(args)
        assert not {'OPENAI_API_KEY','VWORLD_API_KEY','CODEX_ACCESS_TOKEN'} & env.keys()
        if args==['login','status']:
            return 0,b'Logged in using ChatGPT\n'
        assert args[-1]=='-' and '--ignore-user-config' in args and '--ephemeral' in args
        assert args[args.index('--sandbox')+1]=='read-only' and 'forced_login_method="chatgpt"' in args
        disabled={args[i+1] for i,value in enumerate(args[:-1]) if value=='--disable'}
        assert {'computer_use','browser_use','browser_use_external','multi_agent_v2','view_image','image_generation'} <= disabled
        assert 'code_mode_host' not in disabled and args[args.index('--enable')+1]=='code_mode_host'
        assert 'fake-secret' not in prompt and sheet()['pnu'] not in prompt
        assert '송파구' in prompt
        return 0,events([LEAD],items=[search(URL)])
    monkeypatch.setattr(codex_height,'_run',run)
    result=height_research.search_height(sheet(), WHEN, checkpoint=lambda:None)
    assert len(calls)==2 and result['provider']=='CHATGPT_CODEX'
    assert result['leads']==[LEAD] and not result['calculation_enabled']


def test_missing_cli_missing_login_and_api_login(monkeypatch):
    monkeypatch.setattr(codex_height,'_binary',lambda:None)
    assert codex_height.run_lookup({},WHEN)['status']=='CLI_MISSING'
    monkeypatch.setattr(codex_height,'_binary',lambda:'codex.exe')
    for code,msg in [(1,b'Not logged in'),(0,b'Logged in using an API key')]:
        def run(binary,args,**kwargs):
            assert args==['login','status']
            return code,msg
        monkeypatch.setattr(codex_height,'_run',run)
        assert codex_height.run_lookup({},WHEN)['status']=='CHATGPT_LOGIN_REQUIRED'


def test_timeout_quota_and_next_request_after_timeout(monkeypatch):
    monkeypatch.setattr(codex_height,'_binary',lambda:'codex.exe')
    monkeypatch.setattr(codex_height,'_chatgpt_login',lambda *a:True)
    def timeout(*a,**k):
        raise subprocess.TimeoutExpired('cli',1)
    monkeypatch.setattr(codex_height,'_run',timeout)
    assert codex_height.run_lookup({},WHEN)['status']=='SEARCH_TIMEOUT'
    monkeypatch.setattr(codex_height,'_run',lambda *a,**k:(1,b'{"type":"turn.failed","error":{"message":"usage limit reached"}}'))
    assert codex_height.run_lookup({},WHEN)['status']=='QUOTA_OR_RATE_LIMIT'
