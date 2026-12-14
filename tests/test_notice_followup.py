from datetime import date

from app.notice_followup import compare_sheet_altitude, dated_density, review_changes
from app.site_plan_height_reference import _plot_comparison
from tests.test_source_scenarios import inputs


def test_density_reads_both_rows_and_keeps_edge_types_separate():
    heading='건축시설계획 (변경)\n연면적 용적률 높이\n건폐율(%)(%)\n평균 최고\n'
    def row(far):
        return f'21층 25층\n6-1 10,000.5 동대문구 휘경동 35 {far} 이하 이하\n372번지 25,000 공동주택 및부대복리시설이하 이하 (70m (85m\n이하) 이하)\n'
    edges='건축물의 건축선에 ∙ 중앙선 철로변 : 8m\n관한 계획 ∙ 기타 도로변 : 3m'
    text=heading+row(200)+'기정 6-2\n'+row(250)+'변경 6-2\n'+edges
    parsed=_plot_comparison(text)
    assert parsed['before']['far_percent']==200 and parsed['after']['far_percent']==250
    assert parsed['after']['listed_gross_area_m2']==25000
    assert (parsed['after']['average_storeys'],parsed['after']['average_height_m'])==(21,70)
    observation={**parsed,'source':{'issued_on':parsed['issued_on']}}
    parcel={'pnu':parsed['pnu'],'site_plan_height_reference':{'plot_comparison':parsed}}
    scenario=dated_density(parcel,observation,85,25)
    assert scenario['plot_far_budget_m2']==25001.25 and scenario['plot_footprint_budget_m2']==3500.175
    assert not scenario['same_values'] and not scenario['layout_calculation_enabled']
    parcel['sheet_area_observation']={'pnu':parsed['pnu'],'returned_pnu':parsed['pnu'],'value_m2':'10004.5',
                                     'status':'VIEWED_NOT_SURVEYED','acquired_at':'2026-11-07','reference':'https://www.eum.go.kr/'}
    checked=dated_density(parcel,observation,85,25)
    assert checked['sheet_area_comparison']['difference_m2']==4
    assert checked['plot_far_budget_m2']==scenario['plot_far_budget_m2'] and checked['current_site_area_m2'] is None
    parcel['sheet_area_observation']['returned_pnu']='other'
    assert dated_density(parcel,observation,85,25)['sheet_area_comparison'] is None
    assert scenario['plan_building_lines']==[{'boundary_type':'중앙선 철로변','distance_m':8},{'boundary_type':'기타 도로변','distance_m':3}]
    assert dated_density(parcel,{**observation,'plan_block':'6-2'},85,25) is None
    assert _plot_comparison(text.replace('건폐율(%)(%)','다른 표')) is None
    assert _plot_comparison(text.replace('372번지','372-1번지')) is None


def test_followup_excludes_future_and_does_not_claim_current_limit(monkeypatch):
    _,bundle=inputs(monkeypatch)
    parcel=bundle['parcels'][0];basis=parcel['source_observations'][0]
    def notice(title,ref):
        return {'issued_on':'2025-10-01','title':title,'reference':ref,'notice_number':'제1호','plan_trace':{'exact_lot_matched':True}}
    parcel['plan_trace']={'sources':[notice('촉진계획(휘경2구역) 변경','https://example.go.kr/a'),
                                     notice('촉진계획(이문4구역) 변경','https://example.go.kr/b')]}
    review=review_changes(parcel,basis,date(2025,12,31))
    statuses={row['reference']:row['relationship'] for row in review['notices']}
    assert statuses['https://example.go.kr/a']=='SAME_NAMED_ZONE' and statuses['https://example.go.kr/b']=='OTHER_NAMED_ZONE'
    assert len(statuses)==3 and 'project_context' not in review
    assert all(row['issued_on']<='2025-12-31' for row in review['notices'])
    assert review['current_site_limit'] is None and not review['history_complete'] and not review['spatial_overlay_verified']


def test_altitude_equality_is_not_a_ground_height_and_rejects_ambiguous_markings():
    label='대공방어협조구역(해발 153m(지반+건축+옥탑 등))<군사기지 및 군사시설 보호법>'
    parcel={'other_designations':[{'name':label}],'sheet_reference':'https://www.eum.go.kr/','sheet_acquired_at':'2026-11-07'}
    rows=[{'physical_top_height_m':85.4},{'physical_top_height_m':86.8}]
    when=date(2026,11,7)
    result=compare_sheet_altitude(parcel,rows,when)
    assert result['equal_top_base_elevations_m']==[67.6,66.2]
    assert result['legal_building_height_limit_m'] is None and result['verified_site_base_elevation_m'] is None
    for text in [label.replace('153m','135~153m'),label+' 일부저촉',label.replace('옥탑','도로면')]:
        assert compare_sheet_altitude({**parcel,'other_designations':[{'name':text}]},rows,when) is None
    assert compare_sheet_altitude({**parcel,'other_designations':[{'name':label},{'name':label}]},rows,when) is None
    assert compare_sheet_altitude(parcel,rows,date(2025,1,1)) is None
