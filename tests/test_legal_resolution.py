"""Synthetic clause contracts; no user database, keys or external requests."""
import copy
import json

import pytest

from app.legal_resolution import (
    KINDS, _sections, parse_distance_conditions, parse_percentage_conditions,
    resolve_parcel_legal_conditions, resolve_site_legal_conditions,
)
from app.vworld import ProviderError

PNU = '1171010100103200000'
OTHER = '1171010100103210000'
WHEN = '2026-11-03'
TITLE = '서울특별시 도시계획 조례'
BASE = '제44조(용도지역 안에서의 건폐율)\n① 용도지역별 건폐율은 다음 각 호의 비율 이하로 한다.\n1. 제2종일반주거지역: 60퍼센트\n2. 제3종일반주거지역: 50퍼센트'
FAR = '제48조(용도지역 안에서의 용적률)\n① 용도지역별 용적률은 다음 각 호의 비율 이하로 한다.\n1. 제2종일반주거지역: 200퍼센트\n2. 제3종일반주거지역: 250퍼센트'
NORTH = '제35조(일조 등의 확보를 위한 건축물의 높이제한)\n① 전용주거지역이나 일반주거지역에서 정북방향으로 인접 대지경계선으로부터 띄어야 하는 거리는 다음 각 호와 같다.\n1. 높이 10미터 이하인 부분: 인접 대지경계선으로부터 1.5미터 이상\n2. 높이 10미터를 초과하는 부분: 인접 대지경계선으로부터 해당 건축물 각 부분의 높이의 2분의 1 이상\n② 다만 도로 등의 예외는 별도로 정한다.\n④ 같은 대지에서 두 동 이상의 건축물이 마주보고 있는 경우 채광을 위한 창문 등이 있는 벽면으로부터 직각방향으로 건축물 각 부분의 높이의 0.5배 이상'
DAYLIGHT = '제86조(일조 등의 확보를 위한 건축물의 높이 제한)\n③ 공동주택의 각 부분의 높이는 채광을 위한 창문 등이 있는 벽면에서 직각방향으로 인접 대지경계선까지의 수평거리의 2배 이하로 할 것. 다만 기숙사와 준주거지역 등의 예외는 별도로 정한다.'
ANNEX = '제30조(대지 안의 공지)\n건축선 및 인접 대지경계선으로부터 건축물의 각 부분까지 띄어야 하는 거리는 별표 4와 같다.'
HEIGHT = '제60조(건축물의 높이 제한)\n허가권자는 가로구역을 단위로 건축물의 높이를 지정하여 공고할 수 있다.'


def sheet(pnu=PNU, *, zone='제3종일반주거지역', extra=()):
    return {'provider':'EUM','pnu':pnu,'returned_pnu':pnu,'location':'서울특별시 송파구 잠실동 '+str(int(pnu[11:15])),
        'identity_status':'PNU_AND_VISIBLE_LOT_MATCHED','status':'SHEET_COLLECTED','incomplete_groups':[],
        'reference':'https://www.eum.go.kr/sheet','acquired_at':WHEN+'T01:00:00+00:00',
        'designations':[{'name':zone,'code':'UQA123','group':'NATIONAL_PLANNING_ACT','region':pnu[:5]},*copy.deepcopy(list(extra))]}


def source(title=TITLE, *, body=BASE, pnu=PNU, provider='ORDIN', article='제44조'):
    return {'provider':provider,'record_id':'100','title':title,'reference':'https://www.law.go.kr/LSW/ordinInfoP.do?ordinSeq=100',
        'effective_on':'2026-10-01','issued_on':'2026-09-25','acquired_on':WHEN,
        '_exact_current_search':True,'collection_status':'PARTIAL_BODY',
        'article':article,'body':body,'view_text':body,'body_completeness':'MCP_ARTICLE_NOT_CERTIFIED_COMPLETE',
        'parcel_evidence':[{'pnu':pnu,'method':'SERVER_MATCHED_EUM_ARTICLE'}]}


def section(**kwargs):
    return next(_sections(source(**kwargs)))


def materials(*parts, pnu=PNU):
    sections = [{'law_title':s['law_title'],'article_title':s['article_title'],
                 'view_text':s['view_text'],'truncated':s.get('truncated',False)} for s in parts]
    return {'regulations':{'pnu':pnu,'groups':[{'status':'COLLECTED','sources':[
        {'provider':'EUM_ZONE','record_id':pnu[:5]+':UQA123','title':'제3종일반주거지역 규제법령집',
         'reference':'https://www.eum.go.kr/law','law_sections':sections,
         'parcel_evidence':[{'pnu':pnu,'method':'DIRECT_DESIGNATION_LINK'}]}]}]},
        'notices':{'pnu':pnu,'groups':[]}}


class Collector:
    """Tiny read-only source double; requests reveal law names/IDs only."""
    def __init__(self, originals=(), *, failure=None, first_page_other=False):
        self.originals = {(s['title'],s['article']):copy.deepcopy(s) for s in originals}
        self.mcp = self
        self.requests = []
        self.failure = failure
        self.first_page_other = first_page_other

    def search(self, provider, title, page=1, region=None):
        self.requests.append(('search',provider,title,page))
        if self.failure:
            raise ProviderError(self.failure,'합성 공식 연결 실패',502)
        matching = [s for (t,_),s in self.originals.items() if t == title]
        if self.first_page_other and page == 1 and matching:
            return {'items':[{'title':'서울특별시 송파구 도시계획 조례','record_id':'999'}], 'has_more':True}
        return {'items':[{k:matching[0][k] for k in ('record_id','title','effective_on','issued_on')}] if matching else [],'has_more':False}

    def detail(self, provider, record_id, article=None, reference_date=None):
        self.requests.append(('detail',provider,record_id,article,reference_date))
        found = [s for s in self.originals.values() if s['record_id'] == record_id and s['article'] == article]
        if not found:
            raise ProviderError('LAW_MCP_ARTICLE_MISSING','합성 조문 미조회',502)
        return copy.deepcopy(found[0])


def test_exact_zone_table_row_is_verified_source_condition():
    c = parse_percentage_conditions(section(),sheet(),WHEN,'공동주택')
    assert len(c) == 1
    assert c[0]['value'] == 50 and c[0]['zone'] == '제3종일반주거지역'
    assert c[0]['clause'] == '제44조 제2호'
    assert c[0]['status'] == 'VERIFIED_BASE_CANDIDATE'
    assert c[0]['source_condition_enabled'] and not c[0]['calculation_enabled']
    assert c[0]['legal_status'] == 'UNKNOWN'


@pytest.mark.parametrize('change,reason',[
    ('date_missing','REFERENCE_DATE_REQUIRED'),('date_old','SOURCE_HISTORY_FOR_REFERENCE_DATE_UNVERIFIED'),
    ('date_future','SOURCE_NOT_YET_EFFECTIVE'),('effective_missing','SOURCE_EFFECTIVE_DATE_MISSING'),
    ('jurisdiction','ORDINANCE_JURISDICTION_MISMATCH'),('unlinked','PARCEL_SOURCE_LINK_UNVERIFIED'),
    ('truncated','ARTICLE_TRUNCATED'),('use_missing','PLANNED_USE_REQUIRED'),
    ('sheet_partial','PARCEL_SHEET_INCOMPLETE'),('qualified','PARTIAL_ZONE_REQUIRES_SPATIAL_ALLOCATION'),
])
def test_incomplete_applicability_never_enables_source_condition(change,reason):
    s=section(); sh=sheet(); when=WHEN; use='공동주택'
    if change=='date_missing':when=None
    elif change=='date_old':when='2026-10-05'
    elif change=='date_future':s['source']['effective_on']='2026-12-01'
    elif change=='effective_missing':s['source']['effective_on']=None
    elif change=='jurisdiction':s['law_title']='남양주시 도시계획 조례'
    elif change=='unlinked':s['source']['parcel_evidence']=[]
    elif change=='truncated':s['truncated']=True
    elif change=='use_missing':use=None
    elif change=='sheet_partial':sh['status']='SHEET_PARTIAL'
    else:sh['designations'][0]['name']='제3종일반주거지역(저촉)'
    c=parse_percentage_conditions(s,sh,when,use)[0]
    assert reason in c['unresolved_reasons'] and not c['source_condition_enabled']


def test_multiple_zones_have_per_zone_rows_and_no_automatic_minimum():
    sh=sheet(extra=[{'name':'제2종일반주거지역','code':'UQA122','group':'NATIONAL_PLANNING_ACT','region':'11710'}])
    values=parse_percentage_conditions(section(),sh,WHEN,'공동주택')
    assert {c['value'] for c in values}=={50,60}
    assert all(not c['source_condition_enabled'] for c in values)
    assert all('MULTIPLE_OR_MISSING_ZONES_REQUIRE_SPATIAL_ALLOCATION' in c['unresolved_reasons'] for c in values)


@pytest.mark.parametrize('heading',['제47조(건폐율 완화)','제45조(학교의 건폐율)','제44조(특례 건폐율)'])
def test_relaxation_school_and_special_clauses_not_general_base(heading):
    s=section();s['article_title']=heading
    assert parse_percentage_conditions(s,sheet(),WHEN,'공동주택')==[]


def test_exception_and_range_are_not_automatically_scalar():
    s=section();s['view_text']+=' 다만 위원회 심의를 거쳐 달리 정한다.'
    c=parse_percentage_conditions(s,sheet(),WHEN,'공동주택')[0]
    assert c['value']==50 and not c['source_condition_enabled']
    assert 'CLAUSE_EXCEPTIONS_REQUIRE_FACTS' in c['unresolved_reasons']
    s=section();s['view_text']=s['view_text'].replace('50퍼센트','50퍼센트 이상 60퍼센트 이하')
    c=parse_percentage_conditions(s,sheet(),WHEN,'공동주택')[0]
    assert c['value'] is None and 'RANGE_OR_QUALIFIED_ROW_NOT_SCALAR' in c['unresolved_reasons']


def test_national_envelope_never_substitutes_for_local_ordinance():
    s=section(title='국토의 계획 및 이용에 관한 법률 시행령',provider='LAW')
    c=parse_percentage_conditions(s,sheet(),WHEN,'공동주택')[0]
    assert 'NATIONAL_ENVELOPE_REQUIRES_LOCAL_ORDINANCE' in c['unresolved_reasons']
    assert not c['source_condition_enabled']


def test_verified_historical_interval_is_explicit_not_effective_date_only():
    s=section();s['source'].update(history_status='VERIFIED_INTERVAL',verified_effective_from='2026-10-01',verified_effective_to='2026-10-31')
    c=parse_percentage_conditions(s,sheet(),'2026-10-12','공동주택')[0]
    assert c['source_condition_enabled']
    c=parse_percentage_conditions(s,sheet(),'2026-11-03','공동주택')[0]
    assert not c['source_condition_enabled']


def test_north_height_bands_and_facing_distance_remain_different_policies():
    s=section(title='서울특별시 건축 조례',body=NORTH,article='제35조')
    c=parse_distance_conditions(s,sheet(),WHEN,'공동주택')
    by={x['kind']:x for x in c}
    bands=by['NORTH_SUNLIGHT']['policy']['height_bands']
    assert bands[0]['max_height_m']==10 and bands[0]['min_distance_m']==1.5
    assert bands[1]['height_ratio']==0.5
    assert by['BUILDING_SEPARATION']['policy']['height_ratio']==0.5
    assert by['NORTH_SUNLIGHT']['policy']['direction']=='TRUE_NORTH'
    assert by['BUILDING_SEPARATION']['policy']['direction']=='WINDOW_NORMAL'
    assert all(not x['calculation_enabled'] for x in c)


def test_daylight_formula_does_not_treat_h_over_2_as_maximum_height():
    s=section(title='건축법 시행령',body=DAYLIGHT,provider='LAW',article='제86조')
    c=parse_distance_conditions(s,sheet(),WHEN,'공동주택')
    assert len(c)==1 and c[0]['kind']=='DAYLIGHT_BOUNDARY'
    assert c[0]['policy']['maximum_height_per_distance']==2
    assert c[0]['policy']['minimum_distance_per_height']==0.5
    assert c[0]['value'] is None


def test_north_formula_does_not_cross_into_exception_paragraph():
    s=section(title='서울특별시 건축 조례',body=NORTH,article='제35조')
    s['view_text']=s['view_text'].replace('높이의 2분의 1 이상','높이는 별도 검토')
    assert not any(x['kind']=='NORTH_SUNLIGHT' for x in parse_distance_conditions(s,sheet(),WHEN,'공동주택'))


def test_dossier_uses_exact_originals_after_search_pagination_and_keeps_all_seven():
    originals=[source(),source(body=FAR,article='제48조'),
        source(title='서울특별시 건축 조례',body=NORTH,article='제35조'),
        source(title='서울특별시 건축 조례',body=ANNEX,article='제30조'),
        source(title='건축법 시행령',body=DAYLIGHT,provider='LAW',article='제86조')]
    # Distinct synthetic record IDs by document prevent accidental mixing.
    for s in originals:s['record_id']={'서울특별시 도시계획 조례':'100','서울특별시 건축 조례':'200','건축법 시행령':'300'}[s['title']]
    parts=[next(_sections(s)) for s in originals]
    m=materials(*parts); before=copy.deepcopy(m)
    collector=Collector(originals,first_page_other=True)
    d=resolve_parcel_legal_conditions(collector,PNU,reference_date=WHEN,planned_use='공동주택',sheet=sheet(),materials=m)
    assert m==before
    assert set(d['fields'])==set(KINDS)
    assert d['fields']['COVERAGE']['derived_value']==50
    assert d['fields']['FAR']['derived_value']==250
    assert d['fields']['COVERAGE']['source_condition_enabled']
    assert d['fields']['NORTH_SUNLIGHT']['status']=='CONDITIONAL_FORMULA_IDENTIFIED'
    assert d['fields']['DAYLIGHT_BOUNDARY']['status']=='CONDITIONAL_FORMULA_IDENTIFIED'
    assert d['fields']['BOUNDARY_SETBACK']['status']=='SOURCE_CONNECTED'
    assert 'LOCAL_ORDINANCE_ANNEX_REQUIRED' in d['fields']['BOUNDARY_SETBACK']['unresolved_reasons']
    assert d['fields']['HEIGHT']['derived_value'] is None
    assert d['legal_status']=='UNKNOWN' and d['retention']=='TRANSIENT_ONLY' and not d['persistable']
    assert any(r[0]=='search' and r[3]==2 for r in collector.requests)
    assert PNU not in json.dumps(collector.requests)


@pytest.mark.parametrize('designation,presence',[
    ('지구단위계획구역','DESIGNATED_ON_CURRENT_SHEET'),
    ('정비구역(2022-09-22)','OTHER_PLAN_DESIGNATION_REVIEW'),
    ('지구단위계획구역(미수립)','UNKNOWN'),
])
def test_plan_designation_blocks_applicability_without_erasing_base_candidates(designation,presence):
    sh=sheet(extra=[{'name':designation,'code':'UDT100','group':'NATIONAL_PLANNING_ACT','region':'11710'}])
    d=resolve_parcel_legal_conditions(Collector(),PNU,reference_date=WHEN,planned_use='공동주택',sheet=sh,
                                    materials=materials(section()),fetch_originals=False,fetch_plan_trace=False)
    assert d['district_plan']['presence']==presence
    assert not d['district_plan']['plan_absence_confirmed']
    assert d['fields']['COVERAGE']['derived_value']==50
    assert 'SITE_PLAN_PARCEL_DATE_AND_AMENDMENTS_REQUIRED' in d['fields']['COVERAGE']['unresolved_reasons']
    assert not d['calculation_enabled']


def test_zero_notice_results_do_not_mean_no_plan_and_failures_preserve_candidates():
    c=Collector(failure='LAW_MCP_CONNECTION')
    d=resolve_parcel_legal_conditions(c,PNU,reference_date=None,planned_use='공동주택',sheet=sheet(),materials=materials(section()))
    assert d['fields']['COVERAGE']['derived_value']==50
    assert 'REFERENCE_DATE_REQUIRED' in d['fields']['COVERAGE']['unresolved_reasons']
    assert 'PLAN_NOT_IDENTIFIED_IS_NOT_ABSENCE_PROOF' in d['unresolved_reasons']
    assert d['collection_errors'] and all(x['code']=='LAW_MCP_CONNECTION' for x in d['collection_errors'])


def test_cross_parcel_sheet_or_evidence_is_rejected():
    with pytest.raises(ProviderError):
        resolve_parcel_legal_conditions(Collector(),PNU,reference_date=WHEN,planned_use='공동주택',sheet=sheet(OTHER),materials={})
    m=materials(section());m['regulations']['groups'][0]['sources'][0]['parcel_evidence'][0]['pnu']=OTHER
    with pytest.raises(ProviderError):
        resolve_parcel_legal_conditions(Collector(),PNU,reference_date=WHEN,planned_use='공동주택',sheet=sheet(),materials=m)


def test_source_designation_and_original_link_are_not_manufactured():
    m=materials(section());m['regulations']['groups'][0]['sources'][0]['record_id']='11710:UQA122'
    with pytest.raises(ProviderError):
        resolve_parcel_legal_conditions(Collector(),PNU,reference_date=WHEN,planned_use='공동주택',sheet=sheet(),materials=m)
    m=materials(section());m['regulations']['groups'][0]['sources'][0]['parcel_evidence']=[]
    d=resolve_parcel_legal_conditions(Collector([source()]),PNU,reference_date=WHEN,planned_use='공동주택',sheet=sheet(),materials=m)
    c=[x for x in d['fields']['COVERAGE']['candidates'] if x['source']['provider']=='ORDIN'][0]
    assert 'PARCEL_SOURCE_LINK_UNVERIFIED' in c['unresolved_reasons']
    assert not c['source_condition_enabled']


def test_multi_parcel_site_conflicts_are_visible_without_lowest_value_selection():
    second=section(body=BASE.replace('50퍼센트','55퍼센트'),pnu=OTHER)
    result=resolve_site_legal_conditions(Collector(),[PNU,OTHER],reference_date=WHEN,planned_use='공동주택',
        sheets={PNU:sheet(),OTHER:sheet(OTHER)},materials={PNU:materials(section()),OTHER:materials(second,pnu=OTHER)},fetch_originals=False)
    field=result['fields']['COVERAGE']
    assert field['status']=='PER_PARCEL_CONFLICT' and field['derived_value'] is None
    assert [r['derived_value'] for r in field['parcels']]==[50,55]
    assert field['value'] is None and not field['calculation_enabled']


@pytest.mark.parametrize('parcel_ids', [[],[PNU,PNU],['invalid']])
def test_invalid_scope_has_no_external_calls(parcel_ids):
    c=Collector()
    with pytest.raises(ProviderError):
        resolve_site_legal_conditions(c,parcel_ids,reference_date=WHEN,planned_use='공동주택')
    assert not c.requests


def test_plan_attachment_values_keep_scope_and_conflict_and_strip_pdf_pages(monkeypatch):
    import sys
    from types import SimpleNamespace
    trace={'status':'CANDIDATES','plans':[],'sources':[{'body':'PRIVATE_NOTICE_BODY','reference':'https://www.eum.go.kr/notice',
        'attachment_documents':[{'sha256':'a'*64,'pages':[{'page':4,'text':'ENTIRE_PDF_PAGE','text_sha256':'b'*64}]}]}],
        'queries':[],'blockers':['PLAN_CHANGE_CHAIN_UNVERIFIED'],'numeric_candidates':[
            {'kind':'coverage_pct','value':30,'unit':'%','scope':'ARCHITECTURAL_FACILITY_PLAN','page':4,
             'document_sha256':'a'*64,'text_sha256':'b'*64,'clause':'건폐율 30%','conditions':['정비계획 후보'],
             'source':{'provider':'EUM','record_id':'501','reference':'https://www.eum.go.kr/notice'}},
            {'kind':'height_m','value':101,'unit':'m','scope':'ARCHITECTURAL_FACILITY_PLAN','page':4,
             'document_sha256':'a'*64,'text_sha256':'b'*64,'clause':'최고높이 101m','conditions':[],
             'source':{'provider':'EUM','record_id':'501','reference':'https://www.eum.go.kr/notice'}}]}
    seen=[]
    def collect(collector,sheet,**kw):seen.append((sheet['pnu'],kw));return trace
    monkeypatch.setitem(sys.modules,'app.plan_tracking',SimpleNamespace(collect_plan_trace=collect))
    sh=sheet(extra=[{'name':'정비구역(2022-09-22)','code':'UDT100','group':'OTHER_ACTS','region':'11710'}])
    d=resolve_parcel_legal_conditions(Collector(),PNU,reference_date=WHEN,planned_use='공동주택',sheet=sh,
        materials=materials(section()),fetch_originals=False)
    assert seen[0][0]==PNU and seen[0][1]['as_of']==WHEN
    assert d['fields']['COVERAGE']['derived_value'] is None
    assert {c['value'] for c in d['fields']['COVERAGE']['candidates']}=={30,50}
    assert 'CONFLICTING_SOURCE_VALUES_NO_AUTOMATIC_MINIMUM' in d['fields']['COVERAGE']['unresolved_reasons']
    assert d['fields']['HEIGHT']['candidates'][0]['value']==101
    assert d['fields']['HEIGHT']['derived_value'] is None and d['fields']['HEIGHT']['value'] is None
    assert d['fields']['HEIGHT']['candidates'][0]['source']['page']==4
    encoded=json.dumps(d)
    assert 'PRIVATE_NOTICE_BODY' not in encoded and 'ENTIRE_PDF_PAGE' not in encoded
    assert 'document_sha256' in encoded and d['plan_trace']['numeric_candidates'][0]['scope']=='ARCHITECTURAL_FACILITY_PLAN'


def test_fixed_height_only_lists_direct_height_articles_and_keeps_relative_sources():
    parts = [
        section(title='건축법', provider='LAW', body=HEIGHT, article='제60조'),
        section(title='건축법 시행령', provider='LAW', body=DAYLIGHT, article='제86조'),
        section(title='서울특별시 건축 조례', body=NORTH, article='제35조'),
        section(body='제46조(건폐율 등의 완화 적용)\n건축물의 높이 제한은 별도 조문을 참조한다.', article='제46조'),
    ]
    dossier = resolve_parcel_legal_conditions(None, PNU, reference_date=WHEN, planned_use='공동주택',
        sheet=sheet(), materials=materials(*parts), fetch_originals=False, fetch_plan_trace=False)
    fields = dossier['fields']
    assert [s['clause'] for s in fields['HEIGHT']['source_links']] == [parts[0]['article_title']]
    for kind in ('NORTH_SUNLIGHT', 'DAYLIGHT_BOUNDARY', 'BUILDING_SEPARATION'):
        assert fields[kind]['source_links']
        assert fields[kind]['candidates']
