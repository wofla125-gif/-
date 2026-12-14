import json

import httpx
import pytest

from app.height_research import official_url, search_height
from app.legal_resolution import resolve_parcel_legal_conditions
from app.planning import OpenAIPlanner
from tests.test_legal_resolution import sheet, materials


WHEN = '2026-11-05'
URL = 'https://www.eum.go.kr/web/gs/gv/gvGosiDet.jsp?seq=12345'
LEAD = dict(url=URL, issued_on='2024-06-10', title='시험 지구단위계획 변경',
            notice_number='합성고시 제2024-7호', page=4, block='A-1', kind='height_m',
            value=75, remaining='결정도에서 지번과 획지의 일치 확인 필요')


def response(*, leads=None, urls=(URL,), searched=True):
    output = []
    if searched:
        output.append({'type':'web_search_call', 'status':'completed', 'action':{
            'sources':[{'type':'url', 'url':u} for u in urls]}})
    output.append({'type':'message', 'content':[{'type':'output_text',
        'text':json.dumps({'leads':[LEAD] if leads is None else leads}), 'annotations':[]}]})
    return {'status':'completed', 'output':output}


def mock_provider(handler):
    return OpenAIPlanner(key='test-private', model='test-model', enabled=True, transport=httpx.MockTransport(handler))


def run(monkeypatch, raw, **opts):
    monkeypatch.setenv('SITE_AI_HEIGHT_RESEARCH_ENABLED', '1')
    def handle(request):
        assert str(request.url) == 'https://api.openai.com/v1/responses'
        body = json.loads(request.content)
        assert body['store'] is False and body['tools'][0]['type'] == 'web_search'
        assert set(json.loads(body['input'])) == {'소재지','기준일','계획명'}
        assert 'test-private' not in str(body) and sheet()['pnu'] not in str(body)
        return httpx.Response(opts.get('status',200), json=raw)
    return search_height(sheet(), WHEN, checkpoint=lambda:None, provider=mock_provider(handle))


def test_accept_only_official_retrieved_sources_and_bounded_date(monkeypatch):
    extra = [dict(LEAD,url='https://www.seoul.go.kr/never-seen'),
             dict(LEAD,issued_on='2027-01-01'),dict(LEAD,url='https://lookalike.go.kr.invalid/doc')]
    report = run(monkeypatch,response(leads=[LEAD,*extra,LEAD], urls=(URL+'&utm_source=openai',extra[2]['url'])))
    assert report['status'] == 'CITED_LEADS'
    assert report['leads'] == [LEAD] and not report['calculation_enabled']


def test_without_date_dont_repeat_height_and_search_without_evidence_is_unknown(monkeypatch):
    row, = run(monkeypatch,response(leads=[dict(LEAD,issued_on=None)]))['leads']
    assert row['kind'] == 'source_only' and row['value'] is None
    assert run(monkeypatch,response(urls=[]))['status'] == 'NO_CITED_LEADS'
    assert run(monkeypatch,response(searched=False))['status'] == 'SEARCH_FAILED'
    assert run(monkeypatch,{'error':'dummy'},status=401)['status'] == 'ACCESS_DENIED'
    assert run(monkeypatch,{},status=429)['status'] == 'QUOTA_OR_RATE_LIMIT'


@pytest.mark.parametrize('url',['http://www.seoul.go.kr/a','https://a.go.kr@evil.com/a',
    'https://user@seoul.go.kr/a','https://evil.com/a','https://example.go.kr:8443/a'])
def test_unsafe_or_unofficial_url_dropped(url):
    assert official_url(url) is None


def test_disabled_and_cancel_never_call_model(monkeypatch):
    provider = mock_provider(lambda req:pytest.fail('unexpected request'))
    monkeypatch.delenv('SITE_AI_HEIGHT_RESEARCH_ENABLED', raising=False)
    assert search_height(sheet(), WHEN, checkpoint=lambda:pytest.fail(), provider=provider)['status']=='DISABLED'
    monkeypatch.setenv('SITE_AI_HEIGHT_RESEARCH_ENABLED', '1')
    from app.legal_resolution_service import ResolutionCancelled
    def stopped():
        raise ResolutionCancelled()
    with pytest.raises(ResolutionCancelled):
        search_height(sheet(), WHEN, checkpoint=stopped, provider=provider)


def test_gpt_lead_triggers_eum_retrieval_but_never_becomes_engine_rule(monkeypatch):
    from app import height_research, plan_tracking
    from hashlib import sha256
    seen = []
    def trace(collector, parcel, *, as_of, seed_sources):
        assert any(s['record_id']=='12345' for s in seed_sources)
        seen.append(parcel['pnu'])
        text = 'A-1블록 최고높이 75m 이하'
        digest = sha256(text.encode()).hexdigest()
        source = dict(provider='EUM', reference=URL, record_id='12345',
                      notice_number='합성고시 제2024-7호', issued_on='2024-06-10')
        rows = plan_tracking.numeric_plan_candidates([dict(page=4,text=text,text_sha256=digest)],source,digest)
        return dict(sources=[],numeric_candidates=rows)
    monkeypatch.setenv('SITE_AI_HEIGHT_RESEARCH_ENABLED', '1')
    monkeypatch.setattr(height_research,'OpenAIPlanner',lambda:mock_provider(lambda req:httpx.Response(200,json=response())))
    monkeypatch.setattr(plan_tracking,'collect_plan_trace',trace)
    parcel=sheet()
    result=resolve_parcel_legal_conditions(None,parcel['pnu'],reference_date=WHEN,planned_use='공동주택',
        sheet=parcel,materials=materials(),fetch_originals=False,research_height=True)
    assert seen == [parcel['pnu']]
    assert result['gpt_height_research']['leads'][0]['check'] == 'LOCAL_SOURCE_MATCH'
    assert result['fields']['HEIGHT']['derived_value'] is None
    assert result['calculation_enabled'] is False
