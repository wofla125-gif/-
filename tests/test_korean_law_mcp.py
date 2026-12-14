import copy,json
import httpx,pytest
from fastapi.testclient import TestClient
from app.korean_law_mcp import KoreanLawMCP,decode,ENDPOINT
from app.law_sources import OfficialSources
from app.vworld import ProviderError
from app.regulations import SourceChoice,LegalContext,source_review,persistable_draft
from app.parcel_laws import collect_materials,verify_associations
from app.main import create_app
from test_parcel_laws import provider as eum_provider,C

LAW='검색 결과 (총 1건):\n\n📍 정확매칭 (1건):\n1. 합성법 [현행]\n   - 법령ID: 000001\n   - MST: 301\n   - 공포일: 20261001 / 시행일: 20261002\n   - 구분: 법률\n💡 next'
ORDIN='자치법규 검색 결과 (총 1건, 1페이지):\n\n[401] 합성시 건축 조례\n  지자체: 합성시\n  공포일: 20261001\n  시행일: 20261002\n  링크: /DRF?OC=PRIVATE_KEY_MUST_NOT_LEAVE\n\n💡 next'
BODY='법령명: 합성법\n공포일: 20261001\n시행일: 20261002\n\n제3조(건폐율)\n건폐율은45%이다. NONPERSIST_MCP_BODY\n링크: /DRF?OC=PRIVATE_KEY_MUST_NOT_LEAVE\n'


def remote(*,sse=False,version='4.15.21',failure=None):
    seen=[]
    def handler(req):
        assert str(req.url)==ENDPOINT
        raw=json.loads(req.content);seen.append((raw,dict(req.headers)))
        if failure=='http':return httpx.Response(429)
        if raw['method']=='notifications/initialized':return httpx.Response(202)
        if raw['method']=='initialize':result={'protocolVersion':'2024-11-05','serverInfo':{'name':'korean-law','version':version}}
        else:
            assert req.headers['mcp-session-id']=='qa-session'
            args=raw['params'];name=args['name']
            if failure=='tool':result={'isError':True,'content':[{'type':'text','text':'PRIVATE_KEY_MUST_NOT_LEAVE'}]}
            else:
                t=LAW if name=='search_law' else BODY if name=='get_law_text' else ORDIN if args['arguments']['tool_name']=='search_ordinance' else BODY.replace('법령명: 합성법','자치법규명: 합성시 건축 조례')
                result={'content':[{'type':'text','text':t}]}
        packet={'jsonrpc':'2.0','id':raw['id'],'result':result}
        headers={'mcp-session-id':'qa-session'}
        return httpx.Response(200,headers=headers,content=('event: message\ndata: '+json.dumps(packet)+'\n\n').encode() if sse else json.dumps(packet).encode())
    return KoreanLawMCP(httpx.MockTransport(handler)),seen


@pytest.mark.parametrize('sse',[False,True])
def test_handshake_search_details_and_secret_free_links(sse):
    m,seen=remote(sse=sse)
    law=m.search('LAW','합성법');ordin=m.search('ORDIN','합성시 건축 조례')
    assert law['items'][0]['record_id']=='301' and ordin['items'][0]['record_id']=='401'
    result=m.detail('LAW','301','제3조')
    assert result['effective_on']=='2026-10-02' and result['collection_status']=='PARTIAL_BODY'
    assert 'PRIVATE_KEY' not in json.dumps([law,ordin,result])
    assert all('apikey' not in headers for _,headers in seen)
    assert seen[-1][0]['params']['arguments']=={'mst':'301','jo':'제3조'}


@pytest.mark.parametrize('kwargs,code',[({'version':'99.0'},'LAW_MCP_VERSION'),({'failure':'http'},'LAW_MCP_RATE_LIMIT'),({'failure':'tool'},'LAW_MCP_TOOL_ERROR')])
def test_errors_and_unreviewed_version_never_become_empty_success(kwargs,code):
    m,_=remote(**kwargs)
    with pytest.raises(ProviderError) as exc:m.search('LAW','합성법')
    assert exc.value.code==code and 'PRIVATE_KEY' not in str(exc.value)


def test_malformed_and_mismatched_rpc_and_unlisted_tool_rejected():
    for raw in ['garbage','{}',json.dumps({'jsonrpc':'2.0','id':9,'result':{}})]:
        with pytest.raises(ProviderError):decode(raw,2)
    m,seen=remote()
    with pytest.raises(ProviderError):m.call('execute_tool',{'tool_name':'unbounded_external_tool','params':{}})
    with pytest.raises(ProviderError):m.detail('LAW','301','../not-an-article')
    assert not seen


def test_dedicated_key_header_only_and_existing_oc_not_forwarded():
    m,seen=remote();m.api_key='dedicated-session-key'
    collector=OfficialSources('existing-private-oc',mcp=m)
    result=collector.search('LAW','합성법')
    assert all(headers['apikey']=='dedicated-session-key' for _,headers in seen)
    assert 'existing-private-oc' not in json.dumps(seen)
    assert 'dedicated-session-key' not in json.dumps(result)


def test_eum_remains_direct_while_ordinance_and_law_use_mcp(tmp_path):
    eum,requests=eum_provider();m,seen=remote();eum.mcp=m;eum.configured=True
    sheet=eum.parcel_sheet(C);r=collect_materials(eum,sheet,'regulations')
    refs=[s for g in r['groups'] for s in g['sources'] if s['provider']=='LAW']
    assert len(refs)==1 and refs[0]['title']=='합성법'
    assert refs[0]['collection_transport']=='KOREAN_LAW_MCP' and r['status']=='PARTIAL'
    evidence=verify_associations(eum,SourceChoice(provider='LAW',record_id='301',parcel_ids=[C]),[C],{}, {})
    assert evidence[0]['method']=='MCP_MATCHED_EUM_LAW_TITLE'
    with pytest.raises(ProviderError):verify_associations(eum,SourceChoice(provider='LAW',record_id='302',parcel_ids=[C]),[C],{}, {})
    assert all(req.url.host=='www.eum.go.kr' for req in requests)
    sent=json.dumps([body for body,_ in seen]);assert C not in sent and 'NONPERSIST_ZONE_SENTINEL' not in sent
    api=TestClient(create_app(tmp_path/'api.db',legal_provider=eum))
    result=api.get('/api/legal/sources/LAW/301?article=제3조&reference_date=2026-10-01')
    assert result.status_code==200 and result.json()['temporal_status']=='FUTURE_EFFECTIVE'
    assert result.headers['cache-control']=='no-store'


def test_no_first_partial_title_fallback():
    from app.parcel_laws import collect_mcp_references
    eum,_=eum_provider();m,_=remote();eum.mcp=m
    sheet=eum.parcel_sheet(C)
    rows=[{'code':'UQA121','sources':[{'law_sections':[{'law_title':'다른법'}]}]}]
    output,_=collect_mcp_references(eum,sheet,rows)
    assert output[0]['status']=='FETCH_FAILED' and output[0]['sources']==[]


def test_mcp_body_not_in_persisted_draft(tmp_path):
    from test_trial_layout import setup_trial
    from app.regulations import RuleDraftInput,build_draft
    store,p,_=setup_trial(tmp_path/'draft.db');m,_=remote();collector=OfficialSources(mcp=m)
    request=RuleDraftInput(expected_revision=p['revision'],context=LegalContext(),sources=[SourceChoice(provider='LAW',record_id='301')],change_reason='QA source')
    result=build_draft(request,p,collector);assert 'NONPERSIST_MCP_BODY' in json.dumps(result)
    saved=persistable_draft(result)
    assert 'NONPERSIST_MCP_BODY' not in json.dumps(saved) and 'view_text' not in json.dumps(saved)
    assert all(r['value'] is None for r in saved['rules'])


def test_core_laws_precede_other_restrictions_and_article_priority():
    from app.parcel_laws import mcp_titles,mcp_articles
    rows=[{'code':'UQA121','sources':[{'law_sections':[
        {'law_title':'가축분뇨법','article_title':'제1조(목적)','topics':[]},
        {'law_title':'하남시 건축 조례','article_title':'제 34 조(일조)','topics':['sunlight']},
        {'law_title':'하남시 건축 조례','article_title':'제1조(목적)','topics':[]},
        {'law_title':'하남시 건축 조례','article_title':'제34조(중복)','topics':[]},
        {'law_title':'국토의 계획 및 이용에 관한 법률 시행령','article_title':'제84조의2','topics':['coverage_pct']},
    ]}]}]
    assert mcp_titles(rows)[0][1]=='하남시 건축 조례'
    assert mcp_titles(rows)[-1][1]=='가축분뇨법'
    assert mcp_articles(rows,'하남시 건축 조례')==['제34조','제1조']
    assert mcp_articles(rows,'국토의 계획 및 이용에 관한 법률 시행령')==['제84조의2']


def test_article_missing_fails_and_overview_is_not_complete_body():
    m,_=remote()
    with pytest.raises(ProviderError) as exc:m.detail('LAW','301','제86조')
    assert exc.value.code=='LAW_MCP_ARTICLE_MISSING'
    assert m.detail('ORDIN','401')['body_completeness']=='MCP_OVERVIEW_OR_TOC_ONLY'


@pytest.mark.parametrize('body',[
    '제4조(다른 조문)\n이 조문에서 제3조를 인용한다.',
    "'제3조' 조문을 찾을 수 없습니다.\n목차\n제3조(건폐율)",
    '제3조(건폐율)\n제4조(용적률)\n다른 조문에만 본문이 있다.',
    '제3조(건폐율)',
    '제30조(다른 번호)\n요청한 조문은 아니지만 본문이다.',
    '목차 (총 1개 조문)\n제3조(건폐율)\n특정 조문 조회: execute_tool를 사용하세요.',
])
def test_astra_missing_clause_and_toc_are_not_article_body(body):
    from app.korean_law_mcp import require_article_body
    for plain in (False,True):
        with pytest.raises(ProviderError):require_article_body(body,'제3조',plain)


def test_national_plain_heading_requires_its_own_body():
    from app.korean_law_mcp import require_article_body
    require_article_body('법령명: 합성법\n제3조 상한\n건폐율은 별표의 기준에 따른다.','제3조',True)
    with pytest.raises(ProviderError):require_article_body('제3조 상한\n제4조 하한\n다른 조문의 내용이다.','제3조',True)


def test_auto_reference_requests_linked_article_instead_of_toc():
    from app.parcel_laws import collect_mcp_references
    eum,_=eum_provider();m,seen=remote();eum.mcp=m
    rows=[{'code':'UQA121','sources':[{'law_sections':[{'law_title':'합성법','article_title':'제3조(건폐율)','topics':['coverage_pct']}]}]}]
    result,omitted=collect_mcp_references(eum,eum.parcel_sheet(C),rows)
    source=result[0]['sources'][0]
    assert source['requested_articles']==['제3조'] and source['collection_scope']=='EUM_LINKED_ARTICLES_ONLY'
    assert seen[-1][0]['params']['arguments']=={'mst':'301','jo':'제3조'}


def test_mcp_acquisition_metadata_survives_save_and_archive_without_content(tmp_path):
    from test_trial_layout import setup_trial
    from app.regulations import RuleDraftInput,build_draft
    from app.export_store import ExportStore,ResumeInput
    store,p,_=setup_trial(tmp_path/'source.db');m,_=remote()
    request=RuleDraftInput(expected_revision=p['revision'],context=LegalContext(),sources=[SourceChoice(provider='LAW',record_id='301')],change_reason='QA metadata')
    result=build_draft(request,p,OfficialSources(mcp=m))
    saved=store.save_rule_draft(p['id'],p['revision'],result)
    draft=store.rule_drafts(p['id'])[0];source=draft['sources'][0]
    assert source['collection_transport']=='KOREAN_LAW_MCP'
    assert source['upstream_version']=='4.15.21'
    assert source['body_completeness']=='MCP_OVERVIEW_OR_TOC_ONLY'
    assert 'NONPERSIST_MCP_BODY' not in json.dumps(draft)
    dst=ExportStore(tmp_path/'restored.db')
    dst.restore_archive(ResumeInput(archive=store.resume_archive(p['id']),expected_data_class='REAL'))
    assert dst.rule_drafts(p['id'])[0]['sources']==draft['sources']
    assert not dst.get(p['id'])['regulations']['is_current']


def test_acquisition_metadata_cannot_smuggle_provider_prose():
    base={'sources':[{'provider':'LAW','collection_transport':'KOREAN_LAW_MCP','upstream_version':'4.15.15','article':'제86조의2','body_completeness':'MCP_ARTICLE_NOT_CERTIFIED_COMPLETE'}]}
    assert persistable_draft(base)==base
    for key in ('upstream_version','article','body_completeness'):
        bad=copy.deepcopy(base);bad['sources'][0][key]='NONPERSIST_MCP_BODY'
        assert 'NONPERSIST_MCP_BODY' not in json.dumps(persistable_draft(bad))
    bad=copy.deepcopy(base);bad['sources'][0]['collection_transport']='arbitrary prose'
    assert persistable_draft(bad)=={'sources':[{'provider':'LAW'}]}


def test_inline_clause_body_with_trailing_revision_parentheses_is_not_swallowed():
    from app.korean_law_mcp import require_article_body
    require_article_body('자치법규명: 합성시 건축 조례\n제37조(대지 안의 공지) 건축물의 각 부분 사이 거리는 별표 3에 따른다. (개정 2026.10.01)', '제37조')
    with pytest.raises(ProviderError):require_article_body('제37조(대지 안의 공지)', '제37조')
