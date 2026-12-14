"""Review order never becomes normative supremacy or an applicable numeric cap."""
import copy
import json
import pytest
from app.evidence_hierarchy import role,priority,district_status,sections,describe
from app.parcel_laws import parse_sheet,parse_zone,notice_queries,collect_materials
from app.regulations import SourceChoice,RuleDraftInput,LegalContext,build_draft,persistable_draft
from app.law_sources import Page
from app.vworld import ProviderError
from test_parcel_laws import sheet,provider,A,ZONE


@pytest.mark.parametrize('provider_name,title,expected',[
 ('EUM','합성지구 지구단위계획 결정(변경) 및 시행지침','DISTRICT_PLAN'),
 ('EUM','공공주택지구 지구계획 변경 승인','DISTRICT_PLAN'),
 ('LAW','국토의 계획 및 이용에 관한 법률','NATIONAL_FRAMEWORK'),
 ('ORDIN','합성시 도시계획 조례','LOCAL_ORDINANCE'),
 ('EUM_ZONE','합성주거지역 규제법령집','EUM_ACTION'),
 ('EUM','문화유산 보호구역 고시','SITE_RESTRICTION'),
 ('EUM','불명확한 공고','SUPPLEMENTARY')])
def test_candidates_role_is_not_applicability_or_authority_override(provider_name,title,expected):
    s={'provider':provider_name,'title':title,'record_id':'1'};r=role(s)
    assert r['role']==expected and r['applicability']=='UNKNOWN' and not r['selection_is_application']
    if expected=='DISTRICT_PLAN':assert r['authority_kind']=='PLAN_DOCUMENT_CANDIDATE'


def district_sheet(partial=False):
    s=parse_sheet(sheet(),A)
    s['designations'].append({'code':'UQQ300','name':'지구단위계획구역(합성역 주변)','group':'NATIONAL_PLANNING_ACT','region':A[:5]})
    if partial:s.update(status='SHEET_PARTIAL',incomplete_groups=['OTHER_ACTS'])
    return s


def test_district_document_not_found_never_means_no_plan():
    s=district_sheet();d=district_status(s)
    assert d['presence']=='DESIGNATED_ON_CURRENT_SHEET' and d['tracking']=='PLAN_DOCUMENTS_MISSING'
    assert not d['plan_absence_confirmed'] and not d['fallback_is_statutory_approval']
    queries=notice_queries(s);assert queries[0]['query']=='합성역 주변 지구단위계획'
    assert queries[0]['designation_codes']==['UQQ300'] and queries[1]['query']=='지구단위계획'
    assert any(q['query']=='합성주거지역' for q in queries)
    d=district_status(s,[{'provider':'EUM','record_id':'9','title':'다른 지구 지구단위계획 변경'}])
    assert d['tracking']=='CANDIDATES_REQUIRE_PARCEL_DATE_ATTACHMENT_REVIEW' and not d['plan_absence_confirmed']


@pytest.mark.parametrize('state,groups,expected',[
 ('SHEET_COLLECTED',[],'NOT_IDENTIFIED_ON_CURRENT_SHEET'),
 ('SHEET_PARTIAL',['OTHER_ACTS'],'UNKNOWN'),
 ('FETCH_FAILED',[],'UNKNOWN')])
def test_no_designation_vs_incomplete_or_failed_lookup_distinct(state,groups,expected):
    s=parse_sheet(sheet(),A);s.update(status=state,incomplete_groups=groups)
    assert district_status(s)['presence']==expected


@pytest.mark.parametrize('name',['지구단위계획구역(미수립)','지구단위계획구역 해제','지구단위계획 입안 예정'])
def test_ambiguous_or_future_district_names_not_confirmed(name):
    s=district_sheet();s['designations'][-1]['name']=name
    assert district_status(s)['presence']=='UNKNOWN'


def law_bundle():
    return '''<span id="ArServiceManage"><strong class="font_red">합성주거지역</strong>
    <p><span class="SPAN_JO_TITLE">국토계획 합성법 시행령</span><span>- 제85조</span></p>
    <span id="ArService_law"><p>제85조(용적률) 일반 범위와 조례 위임. TRANSIENT_NATIONAL_ONLY</p></span>
    <p><span class="SPAN_JO_TITLE">합성시 도시계획 조례</span><span>- 제55조</span></p>
    <span id="ArService_law"><p>제55조(용도지역의 용적률) 1. 합성주거지역: 210퍼센트 이하. TRANSIENT_LOCAL_ONLY</p></span>
    <p><span class="SPAN_JO_TITLE">합성시 도시계획 조례</span><span>- 제54조</span></p>
    <span id="ArService_law"><p>제54조(용도지역의 건폐율) 합성주거지역: 45퍼센트 이하.</p></span></span>'''


def test_eum_action_provisions_have_separate_local_and_upper_law_context_not_chosen_caps():
    detail=parse_zone(law_bundle(),A[:5]+':UQA121');ss=detail['law_sections']
    assert ss[0]['authority_kind']=='LOCAL_ORDINANCE' and ss[-1]['authority_kind']=='PRESIDENTIAL_DECREE'
    assert any('far_pct' in x['topics'] and '210퍼센트' in x['view_text'] for x in ss)
    assert all(x['applicability']=='UNKNOWN' and x['retention']=='TRANSIENT_ONLY' for x in ss)
    assert all('value' not in x for x in ss)


def test_transient_provisions_and_order_labels_not_retained_in_draft_or_planning_basis():
    c,_=provider();detail=parse_zone(law_bundle(),A[:5]+':UQA121')
    from app.regulations import source_review
    reviewed=source_review(detail,LegalContext())
    assert reviewed['law_sections'] and reviewed['planning_role']['role']=='EUM_ACTION'
    saved=persistable_draft({'sources':[reviewed]});text=json.dumps(saved)
    assert 'law_sections' not in text and 'planning_role' not in text
    assert 'TRANSIENT_LOCAL_ONLY' not in text and '210퍼센트' not in text


def test_collection_attaches_hierarchy_without_changing_values_or_bypassing_source_checks():
    c,seen=provider();s=c.parcel_sheet(A)
    for kind in ['regulations','notices']:
        r=collect_materials(c,s,kind)
        assert r['evidence_hierarchy']['policy']=='district-first-evidence-1'
        assert not r['evidence_hierarchy']['all_candidates_are_rules'] and not r['evidence_hierarchy']['engine_values_changed']
        assert all(x['planning_role']['applicability']=='UNKNOWN' for g in r['groups'] for x in g['sources'])


def test_display_budget_does_not_claim_complete_provision_text():
    raw=law_bundle().replace('45퍼센트 이하.','45퍼센트 이하.'+' 본문'*30000)
    s=parse_zone(raw,A[:5]+':UQA121')['law_sections']
    assert sum(len(x['view_text']) for x in s)<=60000 and any(x['truncated'] for x in s)


def test_public_housing_project_plan_not_hidden_in_generic_fallback():
    s=parse_sheet(sheet(),A);s['designations'].append({'code':'UUT210','name':'공공주택지구(남양주왕숙지구)','group':'OTHER_ACTS','region':A[:5]})
    d=district_status(s);assert d['presence']=='OTHER_PLAN_DESIGNATION_REVIEW' and d['tracking']=='PLAN_DOCUMENTS_MISSING'
    assert notice_queries(s)[0]['query']=='남양주왕숙지구 지구계획'


def test_ambiguous_law_title_is_not_guessed_and_is_diagnosed():
    raw=law_bundle().replace('<span class="SPAN_JO_TITLE">합성시 도시계획 조례</span>','<span class="SPAN_JO_TITLE">합성시 도시계획 조례</span><span class="SPAN_JO_TITLE">다른 법</span>')
    detail=parse_zone(raw,A[:5]+':UQA121')
    assert detail['law_sections_coverage']['unattributed_blocks']==2
    assert not any(s['law_title']=='합성시 도시계획 조례' for s in detail['law_sections'])


@pytest.mark.parametrize('title',['건축법 시행규칙','국토의 계획 및 이용에 관한 법률 시행령'])
def test_ministerial_rule_is_not_local_ordinance(title):
    assert role({'provider':'LAW','title':title})['role']=='NATIONAL_FRAMEWORK'


def test_attachment_only_plan_role_survives_as_enum_without_attachment_or_body():
    from app.regulations import source_review
    from app.law_sources import bibliography
    s=bibliography('EUM','701','도시관리계획 결정');s.update(body='TRANSIENT_ATTACHMENT_BODY',attachments=['합성지구 지구단위계획 시행지침.pdf'])
    saved=persistable_draft({'sources':[source_review(s,LegalContext())]})['sources'][0]
    assert saved['planning_review_role']=='DISTRICT_PLAN' and saved['planning_review_policy']=='district-first-evidence-1'
    assert 'attachments' not in saved and 'TRANSIENT' not in json.dumps(saved)
    saved['planning_review_role']=['invalid'];assert 'planning_review_role' not in persistable_draft({'sources':[saved]})['sources'][0]
