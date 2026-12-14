"""Absence, datum, query coverage and transient provenance regression."""
import copy
import pytest
from app.height_restrictions import build_height_review, height_article_jobs, MILITARY, PLANNING
from app.legal_resolution import _fetch_originals, resolve_parcel_legal_conditions
from tests.test_legal_resolution import sheet, PNU, WHEN


def audit(extra=(), **kwargs):
    sh=sheet(extra=[{'name':name,'code':'UNE200'} for name in extra])
    return build_height_review(sh, kwargs.pop('originals', []), kwargs.pop('trace', {}), reference_date=WHEN, **kwargs)


def route(result, name):
    return next(r for r in result['routes'] if r['id']==name)


def test_air_defense_range_is_not_ground_height_or_absolute_limit():
    r=audit(['대공방어협조구역(77-257m)'])
    row=route(r,'AIR_DEFENSE')
    assert row['status']=='CONSULTATION_SCOPE_REVIEW_REQUIRED'
    assert row['designations'][0]['name']=='대공방어협조구역(77-257m)'
    assert row['height_limit_m'] is row['altitude_limit_m'] is r['height_limit_m'] is None
    assert not row['calculation_enabled'] and not r['absence_verified']
    assert r['relative_height_constraints']==['DAYLIGHT_BOUNDARY','NORTH_SUNLIGHT','BUILDING_SEPARATION']


@pytest.mark.parametrize('name,rid',[
 ('비행안전구역(제6구역)','MILITARY_FLIGHT'),('장애물제한표면구역','AIRPORT'),
 ('최고고도지구','HEIGHT_DISTRICT'),('중점경관관리구역(주요산 주변)','LANDSCAPE'),
 ('역사문화환경보존지역','HERITAGE'),('천연기념물 보호구역','HERITAGE'),
 ('무선방위측정장치보호구역','RADIO'),('재정비촉진지구','PLAN'),
 ('제한보호구역','MILITARY_PROTECTION'),('개발제한구역','OTHER')])
def test_designation_routes_are_not_lost(name,rid):
    assert route(audit([name]),rid)['designations']


def test_empty_sheet_and_zero_plan_search_do_not_prove_absence():
    r=build_height_review(dict(sheet(), designations=[]),[],{'status':'COLLECTED','sources':[]},reference_date=WHEN)
    assert not r['absence_verified'] and r['fixed_maximum_status']=='UNRESOLVED'
    assert all(not x['absence_verified'] for x in r['routes'])


def test_reviewed_notice_scope_enables_distance_review_without_claiming_legal_absence():
    trace = dict(collection_coverage={'height_notice_search_complete':True},
                 blockers=['EXACT_PARCEL_PLAN_NOT_IDENTIFIED'])
    assert audit(trace=trace)['direct_cap_search_status'] == 'NO_CAP_FOUND_IN_REVIEWED_NOTICES'
    assert not audit(trace=trace)['absence_verified']
    assert audit(['대공방어협조구역'], trace=trace)['direct_cap_search_status'] == 'INCOMPLETE'
    assert audit(trace=dict(trace, blockers=['PLAN_ATTACHMENTS_NOT_ALL_READ']))['direct_cap_search_status'] == 'INCOMPLETE'
    assert audit(trace=trace, research={'leads':[{'kind':'source_only'}]})['direct_cap_search_status'] == 'POTENTIAL_CAP_FOUND'
    assert not audit(trace=trace, research={'leads':[{'kind':'source_only'}]})['direct_cap_review_sources']


def test_review_label_requires_height_document_and_no_matching_parcel_row():
    source = {'reference':'https://www.eum.go.kr/web/gs/gv/gvGosiDet.jsp?seq=483',
              'title':'합성 지구단위계획 지침', 'notice_number':'합성 제2025-14호'}
    candidate = {'source':source, 'page':7, 'kind':'max_floors', 'value':16, 'unit':'storeys'}
    trace = {'numeric_candidates':[dict(candidate, address_row_pnu='1171010100100010000'), candidate],
             'sources':[dict(source,plan_trace={'direct_cap_mention':True, 'exact_lot_matched':True})]}
    unknown = audit(trace=trace)
    assert unknown['direct_cap_search_status'] == 'CAP_DOCUMENT_PARCEL_UNMATCHED'
    assert unknown['direct_cap_review_sources'] == [dict(source,page=7)]
    assert not unknown['direct_cap_parcel_matches']

    trace['numeric_candidates'].append(dict(candidate,address_row_pnu=PNU))
    found = audit(trace=trace)
    assert found['direct_cap_search_status'] == 'PARCEL_CAP_FOUND'
    assert not found['direct_cap_review_sources']
    assert [row['value'] for row in found['direct_cap_parcel_matches']] == [16]


def test_notice_with_only_plan_subject_or_search_failure_has_no_height_review_link():
    trace = {'status':'FETCH_FAILED',
             'sources':[{'reference':'https://www.eum.go.kr/web/gs/gv/gvGosiDet.jsp?seq=483',
                         'plan_trace':{'direct_cap_mention':False}}]}
    report = audit(trace=trace)
    assert report['direct_cap_search_status'] == 'INCOMPLETE'
    assert not report['direct_cap_review_sources']


def test_incomplete_sheet_error_and_unknown_designations_stay_visible():
    sh=sheet(extra=[{'name':'새로운 특별제한구역','code':'ABC123'}]);sh['status']='SHEET_PARTIAL'
    r=build_height_review(sh,[],{},reference_date=WHEN)
    assert r['unclassified_designations'][0]['name']=='새로운 특별제한구역'
    assert all(x['status']=='SHEET_INCOMPLETE' for x in r['routes'])


def test_failed_military_fetch_keeps_designation_and_error_not_absence():
    r=audit(['대공방어협조구역(77-257m)'],collection_errors=[{'title':MILITARY,'code':'LAW_MCP_RATE_LIMIT'}])
    row=route(r,'AIR_DEFENSE')
    assert row['status']=='SOURCE_FETCH_INCOMPLETE' and row['designations']
    assert row['collection_errors'][0]['code']=='LAW_MCP_RATE_LIMIT'


def test_plan_number_is_candidate_and_does_not_silence_other_routes():
    r=audit(['대공방어협조구역'],trace={'numeric_candidates':[{'kind':'height_m','value':50,'unit':'m'}]})
    assert route(r,'PLAN')['candidates'][0]['value']==50
    assert r['height_limit_m'] is None and not r['absence_verified']


def test_current_text_requires_matching_acquisition_day():
    src={'title':MILITARY,'article':'제13조','effective_on':'2024-07-17','acquired_on':'2026-11-02','_exact_current_search':True,'body':'제13조(협의)\nnever expose full text 원문 시험 문장'}
    r=audit(['대공방어협조구역'],originals=[src])
    assert not route(r,'AIR_DEFENSE')['collected_sources'][0]['reference_date_verified']
    src['acquired_on']=WHEN
    r=audit(['대공방어협조구역'],originals=[src])
    assert route(r,'AIR_DEFENSE')['collected_sources'][0]['reference_date_verified']
    assert 'never expose full text' not in str(r)


@pytest.mark.parametrize('body,completeness',[('',None),('제13조(협의)\n원문이 아닌 목차 표기입니다.','MCP_OVERVIEW_OR_TOC_ONLY'),('제13조(협의)',None)])
def test_empty_toc_and_heading_only_are_not_collected_provisions(body,completeness):
    src={'title':MILITARY,'article':'제13조','body':body,'body_completeness':completeness}
    assert not route(audit(['대공방어협조구역'],originals=[src]),'AIR_DEFENSE')['collected_sources']


def test_height_jobs_add_consultation_articles_without_unrelated_heritage_calls():
    jobs=height_article_jobs(sheet(extra=[{'name':'대공방어협조구역'}]))
    assert ('LAW',MILITARY,'제13조') in jobs
    assert ('LAW',MILITARY+' 시행령','제13조') in jobs
    assert ('LAW',PLANNING,'제71조') in jobs
    assert not any('유산' in j[1] for j in jobs)
    assert len(jobs)==len(set(jobs))
    radio=height_article_jobs(sheet(extra=[{'name':'무선방위측정장치보호구역'}]))
    assert ('LAW','전파법','제52조') in radio
    assert ('LAW','전파법','제51조') not in radio  # Current article 51 concerns space-weather disasters.


def test_separate_height_budget_preserves_core_and_reports_omissions(monkeypatch):
    import app.legal_resolution as mod
    core=[('LAW','합성 법률',f'제{i}조') for i in range(1,20)]
    monkeypatch.setattr(mod,'_core_articles',lambda sections:core)
    monkeypatch.setattr(mod,'_fetch_title_articles',lambda collector,sh,sections,jobs,checkpoint=None:([{'job':j} for j in jobs],[]))
    rows,errors=_fetch_originals(None,sheet(extra=[{'name':'대공방어협조구역'}]),[])
    jobs=[r['job'] for r in rows]
    assert all(j in jobs for j in core[:18])
    assert ('LAW',MILITARY,'제13조') in jobs
    assert any(e['code']=='ARTICLE_COLLECTION_LIMIT' for e in errors)


def test_real_resolver_response_contains_audit_without_mutating_inputs():
    sh=sheet(extra=[{'name':'대공방어협조구역(77-257m)','code':'UNE200'}]);before=copy.deepcopy(sh)
    r=resolve_parcel_legal_conditions(None,PNU,reference_date=WHEN,planned_use='공동주택',sheet=sh,
        materials={'regulations':{'groups':[]},'notices':{'groups':[]}},fetch_originals=False,fetch_plan_trace=False)
    assert r['height_review']['pnu']==PNU and not r['height_review']['absence_verified']
    assert sh==before and r['fields']['HEIGHT']['value'] is None
