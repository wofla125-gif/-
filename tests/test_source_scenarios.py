from copy import deepcopy
import pytest
from app import site_plan_height_reference as gazette
from app.source_scenarios import compile_scenarios
from tests.test_site_plan_height_reference import TABLE, parcel


def inputs(monkeypatch, table=TABLE):
    # The mock replaces PDF reading only. The actual changed-row parser selects
    # the second (maximum) column, then the standard engine computes floors.
    monkeypatch.setattr(gazette,'_page_text',lambda _:table)
    source=gazette.collect_site_height_reference(parcel(),'2026-11-07',fetch=lambda:b'fixture')
    project={'id':'site','revision':3,'site':{'selected_parcel_ids':[gazette.PNU]},
             'regulations':{'context':{'planned_use':'공동주택'}},'business_scope':{'mode':'GENERAL_NEW_BUILD'}}
    row={'pnu':gazette.PNU,'location':parcel()['location'],'planned_use':'공동주택','reference_date':'2026-11-07',
         'source_observations':source['numeric_candidates'],'fields':{}}
    data={'format':'SITE_LEGAL_DOSSIER_1','input_revision':3,'project_id':'site','planned_use':'공동주택',
          'reference_date':'2026-11-07','parcel_ids':[gazette.PNU],'parcels':[row],'failures':[]}
    return project,data


def test_dated_source_changes_shared_engine_result_and_reserves_roof(monkeypatch):
    def calculate(text):
        project,dossier=inputs(monkeypatch,text)
        case,=compile_scenarios(project,dossier)['scenarios']
        assert case['legal_status']=='UNKNOWN' and case['persistable'] is False
        return case['calculation']['rows']
    upper=calculate(TABLE)
    lower=calculate(TABLE.replace('91.5m','47.5m'))
    assert max(r['body_storeys'] for r in upper)==26
    assert max(r['body_storeys'] for r in lower)<26
    assert all(r['physical_segments_count']<=27 and r['physical_top_height_m']<=47.5 for r in lower)


@pytest.mark.parametrize('change',['wrong_pnu','wrong_use','wrong_block','future','conflict','wrong_revision','missing_unit','name_only','different_project'])
def test_ambiguous_or_mismatched_source_is_not_executed(monkeypatch,change):
    project,data=inputs(monkeypatch)
    rows=data['parcels'][0]['source_observations']
    if change=='wrong_pnu':
        for r in rows:r['parcel_binding']['pnu']='1171010100103200000'
    if change=='wrong_use':project['regulations']['context']['planned_use']='업무시설'
    if change=='wrong_block':
        for r in rows:r['plan_block']='6-2'
    if change=='future':
        for r in rows:r['source']['issued_on']='2026-11-08'
    if change=='conflict':rows.append(dict(deepcopy(rows[0]),value=20))
    if change=='wrong_revision':data['input_revision']=2
    if change=='missing_unit':rows[1]['unit']='m'
    if change=='name_only':
        for r in rows:r.pop('parcel_binding')
    if change=='different_project':data['project_id']='another'
    result=compile_scenarios(project,data)
    assert not result['scenarios'] and result['blocked'] and not result['layout_calculation_enabled']


def test_partial_project_never_aggregates_other_parcel(monkeypatch):
    project,data=inputs(monkeypatch)
    second='1171010100103200000'
    project['site']['selected_parcel_ids'].append(second)
    data['parcel_ids'].append(second);data['failures'].append({'pnu':second})
    bundle=compile_scenarios(project,data)
    assert [c['pnu'] for c in bundle['scenarios']]==[gazette.PNU]
    assert bundle['all_parcels_collected'] is False and any(b['pnu']==second for b in bundle['blocked'])
    assert not bundle['layout_calculation_enabled']
