import copy
import json

import httpx
import pytest

from app.export_store import ExportStore,ResumeInput
from app.geometry import canonical_hash,GeometryError
from app.law_sources import OfficialSources
from app.legal_interpretation import pure_articles,verify_suggestions,retained_receipts,validate_retained_context
from app.planning import analyze,PlanningRequest,published_proposal
from app.vworld import ProviderError
from test_parcel_laws import client,provider,A,B


def article(quote='4. 합성주거지역:45퍼센트 이하',title='건폐율',law='시험건축법'):
    return f'''<span id="ArServiceManage"><strong class="font_red">합성주거지역</strong>
    <p><span class="SPAN_JO_TITLE">{law}</span><span class="SPAN_ALLJO node0">- 제84조</span></p>
    <span id="ArService_law"><p><span class="SPAN_ALLJO">제84조({title})</span><span class="lconbtn02">건폐율</span></p>
    <p><span class="SPAN_ALLJO">{quote}</span></p></span></span>'''


def packet(**kwargs):
    p=pure_articles(article(**kwargs),'11305:UQA121')[0]
    p.update(article_id='parcel_EUM_ZONE_11305_UQA121:a0',source_id='parcel_EUM_ZONE_11305_UQA121',parcel_ids=[A],reference='https://www.eum.go.kr/web/ar/lw/lwLawDet.jsp?authCd=11305&ucode=UQA121')
    return p


def suggestion(p,value=45.,field='coverage_limit_percent'):
    return dict(article_id=p['article_id'],paragraph_no=1,field=field,value=value,quote=p['paragraphs'][1])


def test_pure_boundary_exact_clause_and_partial_pnu_never_apply():
    p=packet();r=verify_suggestions([suggestion(p)],[p],[A,B],None)[0]
    assert r['value']==45 and not r['selected_pnu_set_complete']
    assert r['status']=='TEXT_VERIFIED_APPLICABILITY_UNKNOWN' and not r['calculation_applied']
    assert 'PARCEL_SCOPE_PARTIAL' in r['review_required_reasons']
    retained=retained_receipts([r])[0]
    assert 'value' not in retained and 'quote' not in retained and 'paragraphs' not in retained


@pytest.mark.parametrize('change',['guide','missing_title','wrong_heading','nested_editorial','extra_exception_sibling','div_not_span','outside_manage'])
def test_source_boundary_changes_do_not_turn_into_pure_complete_articles(change):
    t=article()
    if change=='guide':t=t.replace('시험건축법','건폐율을 이해하는 방법')
    if change=='missing_title':t=t.replace('SPAN_JO_TITLE','changed')
    if change=='wrong_heading':t=t.replace('- 제84조','- 제85조')
    if change=='nested_editorial':t=t.replace('<p><span class="SPAN_ALLJO">4.', '<p><span class="lconbtn02"><span class="SPAN_ALLJO">4.').replace('</p></span></span>','</span></p></span></span>')
    if change=='extra_exception_sibling':t=t.replace('45퍼센트 이하</span>','45퍼센트 이하</span><span>다만 다른 경우 제외</span>')
    if change=='heading_body_canary':t=t.replace('제84조(건폐율)</span>','제84조(건폐율) OWNED_BODY_CANARY</span>')
    if change=='div_not_span':t=t.replace('<span id="ArService_law">','<div id="ArService_law">')
    if change=='outside_manage':t=t.replace('id="ArServiceManage"','id="elsewhere"')
    try:r=pure_articles(t,'11305:UQA121')
    except ProviderError:r=[]
    assert r==[]


def test_nonzero_heading_locator_and_body_after_heading_stays_transient():
    t=article().replace('node0','node23').replace('제84조(건폐율)</span>','제84조(건폐율) OWNED_BODY_CANARY</span>')
    a=pure_articles(t,'11305:UQA121')[0]
    assert a['title']=='제84조(건폐율)' and 'OWNED_BODY_CANARY' in a['paragraphs'][0]
    p=packet();p.update(a);r=verify_suggestions([suggestion(p)],[p],[A],None)
    assert 'OWNED_BODY_CANARY' not in json.dumps(retained_receipts(r))


@pytest.mark.parametrize('quote,value,title,field',[
    ('4. 합성주거지역:60퍼센트 이상',60,'건폐율','coverage_limit_percent'),
    ('4. 합성주거지역:60퍼센트의120퍼센트 이하',120,'건폐율','coverage_limit_percent'),
    ('4. 합성주거지역:1,200퍼센트 이하',200,'용적률','far_limit_percent'),
    ('4. 합성주거지역:5.5층 이하',5,'층수','maximum_storeys'),
    ('4. 합성주거지역:전용면적70㎡ 초과 주택의 건축물면적은100㎡ 이하',100,'주택규모','maximum_exclusive_area_m2'),
    ('4. 합성주거지역:용적률45퍼센트 이하',45,'건폐율','coverage_limit_percent'),
    ('4. 합성주거지역:40~60퍼센트 이하',60,'건폐율','coverage_limit_percent'),
    ('4. 합성주거지역:45퍼센트 이하. 다만 예외를 적용한다.',45,'건폐율','coverage_limit_percent'),
    ('4. 합성주거지역:이 경우 별표의45퍼센트 이하',45,'건폐율','coverage_limit_percent')])
def test_ambiguous_or_wrong_metric_numeric_substrings_fail_closed(quote,value,title,field):
    p=packet(quote=quote,title=title)
    with pytest.raises(GeometryError):verify_suggestions([suggestion(p,value,field)],[p],[A],None)


@pytest.mark.parametrize('quote,value,title,field',[
    ('4. 합성주거지역:1,200퍼센트 이하',1200,'용적률','far_limit_percent'),
    ('4. 합성주거지역:100분의45 이하',45,'건폐율','coverage_limit_percent'),
    ('4. 합성주거지역:7층 이하',7,'층수','maximum_storeys'),
    ('4. 합성주거지역:전용면적60㎡ 이하',60,'주택규모','maximum_exclusive_area_m2')])
def test_supported_complete_grammar_is_only_conditional_candidate(quote,value,title,field):
    p=packet(quote=quote,title=title);r=verify_suggestions([suggestion(p,value,field)],[p],[A],'2026-10-26')[0]
    assert r['value']==value and not r['calculation_applied']


class LegalPlanner:
    def propose(self,context):
        self.context=context
        p=published_proposal(context)
        source=context['legal_text_inputs'][0]
        p.source_suggestions=[__import__('app.legal_interpretation',fromlist=['ClauseSuggestion']).ClauseSuggestion(**suggestion(source))]
        p.summary='OWNED_FREE_TEXT_CANARY 原文';p.search_reason=source['paragraphs'][1];p.missing_inputs=['OWNED_MISSING_CANARY']
        return p,{'mode':'TEST_DOUBLE','status':'COMPLETED'}


def legal_provider():
    base,_=provider()
    def handle(request):
        if request.url.path.endswith('lwLawDetContentsAjax.jsp'):
            return httpx.Response(200,content=article().encode('euc-kr'))
        return base._transport.handle_request(request)
    return OfficialSources(transport=httpx.MockTransport(handle))


def prepared(tmp_path):
    _,p,path,_=client(tmp_path);store=ExportStore(path);planner=LegalPlanner()
    r=analyze(store,p['id'],PlanningRequest(expected_revision=p['revision'],parcel_sources=[dict(provider='EUM_ZONE',record_id='11305:UQA121',parcel_ids=[A,B])]),planner,legal_provider=legal_provider())
    return store,p,planner,r


def test_real_analysis_code_receives_clause_but_plan_archive_only_receipts(tmp_path):
    store,p,planner,r=prepared(tmp_path)
    assert planner.context['legal_text_inputs'][0]['paragraphs'][1]=='4. 합성주거지역:45퍼센트 이하'
    assert planner.context['source_interpretation']['status']=='PURE_STATUTE_INPUTS_AVAILABLE'
    assert planner.context['source_interpretation']['body_transfer_status']=='PURE_ART7_STATUTORY_SPANS_ONLY'
    assert r['interpretation_preview'][0]['value']==45
    assert not r['interpretation_preview'][0]['calculation_applied']
    assert r['brief']['effective']['coverage_limit_percent'] is None
    assert r['brief']['proposal']['source_suggestions']==[]
    receipts=r['brief']['input']['source_interpretation']['receipts']
    assert receipts[0]['selected_pnu_set_complete'] and 'value' not in receipts[0]
    archived=store.resume_archive(p['id']);raw=json.dumps(archived,ensure_ascii=False)
    for forbidden in ['45퍼센트','OWNED_FREE_TEXT_CANARY','OWNED_MISSING_CANARY','legal_text_inputs','paragraphs','"quote"']:
        assert forbidden not in raw
    target=ExportStore(tmp_path/'new.db');target.restore_archive(ResumeInput(archive=archived,expected_data_class='SYNTHETIC_TEST'))
    assert not target.get(p['id'])['planning_brief']['is_current']
    assert target.get(p['id'])['planning_versions'][0]==r['brief']


@pytest.mark.parametrize('change',['context_packet','context_quote','receipt_value','receipt_quote','receipt_paragraphs','gap_source','gap_count','gap_type','gap_reason_missing','uppercase_packet','mixedcase_quote'])
def test_rehashed_archives_cannot_smuggle_transient_law_or_candidate_values(tmp_path,change):
    store,p,_,_=prepared(tmp_path);a=store.resume_archive(p['id']);row=a['tables']['projects'][0];raw=json.loads(row['body']);b=raw['planning_versions'][0];ctx=b['input'];data=ctx['source_interpretation'];receipt=data['receipts'][0]
    if change=='context_packet':ctx['legal_text_inputs']=[{'paragraphs':['OWNED_FORGED_SOURCE']}]
    elif change=='context_quote':ctx['quote']='OWNED_FORGED_SOURCE'
    elif change=='uppercase_packet':ctx['LEGAL_TEXT_INPUTS']=[{'Paragraphs':['OWNED_FORGED_SOURCE']}]
    elif change=='mixedcase_quote':ctx['design_feedback']['Quote']='OWNED_FORGED_SOURCE'
    elif change=='receipt_value':receipt['value']=45
    elif change=='receipt_quote':receipt['quote']='OWNED_FORGED_SOURCE'
    elif change=='receipt_paragraphs':receipt['paragraphs']=['OWNED_FORGED_SOURCE']
    elif change=='gap_source':data['gaps']=[{'source_id':'OWNED_FORGED_SOURCE','reason':'LEGAL_INVALID_RESPONSE'}]
    elif change=='gap_count':data['gaps']=[{'source_id':None,'reason':'SOURCE_PACKET_LIMIT','omitted':'OWNED_FORGED_SOURCE'}]
    elif change=='gap_type':data['gaps']=['OWNED_FORGED_SOURCE']
    else:data['gaps']=[{'source_id':None}]
    b['input_sha256']=canonical_hash(ctx);b['sha256']=canonical_hash({k:v for k,v in b.items() if k!='sha256'});raw['planning_brief']=copy.deepcopy(b);row['body']=json.dumps(raw);a['sha256']=canonical_hash({k:v for k,v in a.items() if k!='sha256'})
    from app.project_archive import validate
    with pytest.raises(GeometryError) as caught:validate(a,'SYNTHETIC_TEST')
    assert caught.value.code=='PLANNING_SOURCE_RETENTION'
