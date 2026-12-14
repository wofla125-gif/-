"""Owned contract fixtures, never live provider geometry or the user's DB."""
import copy
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from shapely.geometry import box, mapping, shape

from app.main import create_app
from app.export_store import ExportStore
from app.geometry import GeometryError
from app.models import ProjectCreate, ProjectUpdate
from app.trial_layout import TrialLayoutInput, preview


def setup_trial(path):
    store = ExportStore(path)
    p = store.create(ProjectCreate(name='독자 작성 API 계약 대역', input_address='실대지 아님: 계약 시험 좌표'))
    p = store.update(p['id'], ProjectUpdate(expected_revision=p['revision'], name=p['name'], input_address=p['input_address'],
                                          selected_parcel_ids=['4145010100100010001'], project_scope_confirmed=True))
    payload = dict(expected_revision=p['revision'], project_scope_confirmed=True,
                   coordinates={'format':'PROJECTED_GEOMETRY_V1','crs':'EPSG:5186','unit':'m','axis_order':'xy','origin':[200000,550000]},
                   sources=[{'id':'fixture','title':'직접 작성한 일시 API 계약 대역','provider':'격리 시험',
                             'reference':'owned-fixture-only','acquired_on':'2026-10-29','retention':'TRANSIENT_ONLY',
                             'rights_basis':'실제 외부 제공자료가 아닌 독자 작성 테스트 좌표','data_class':'REAL'}],
                   parcels=[{'id':'parcel','pnu':p['site']['selected_parcel_ids'][0],'source_id':'fixture',
                             'geometry':mapping(box(0,0,75,65))}], change_reason='격리 계약 시험')
    return store, p, json.loads(json.dumps(payload))


def dump(store):
    with store.connect() as db:
        return '\n'.join(db.iterdump())


def test_current_site_trial_renders_computed_buildings_and_never_writes(tmp_path):
    store,p,raw=setup_trial(tmp_path/'trial.db')
    client=TestClient(create_app(store.path))
    before=dump(store)
    r=client.post(f"/api/projects/{p['id']}/trial-layout",json=raw)
    assert r.status_code==200,r.text
    result=r.json()
    assert result['candidates']
    assert result['can_persist'] is False and result['actual_site_verified'] is False
    assert result['building_data_class']=='SYNTHETIC_TEST' and result['site_data_class']=='REAL'
    assert result['legal_status']=='UNKNOWN' and result['actual_valid_parking_capacity'] is None
    for row in result['candidates']:
        assert row['trial_only'] and not row['actual_suitability']
        site=shape(row['preview_geometry']['site'])
        buildings=[shape(b['geometry']) for b in row['preview_geometry']['buildings']]
        assert all(site.covers(b) for b in buildings)
        assert row['total_units']==sum(row['unit_counts'].values())
    assert dump(store)==before
    assert client.get('/api/status').json()['transient_trial_version']=='transient-trial-3'
    # The ephemeral IDs have no persistent library/selection/run records.
    for route in ('library/versions','layout-search/runs','selected-layouts'):
        assert client.get(f"/api/projects/{p['id']}/{route}").json()==[]
    assert r.headers['cache-control']=='no-store'


@pytest.mark.parametrize('change,code',[
    ({'expected_revision':1},'REVISION_CONFLICT'),
    ({'project_scope_confirmed':False},'TRIAL_SCOPE'),
    ({'roads_status':'REVIEWED'},'TRIAL_SCOPE_UNSUPPORTED'),
])
def test_invalid_trial_is_rejected_without_mutation(tmp_path,change,code):
    store,p,raw=setup_trial(tmp_path/'reject.db');before=dump(store)
    with pytest.raises(GeometryError) as e:preview(TrialLayoutInput(**{**raw,**change}),p)
    assert e.value.code==code and dump(store)==before


def test_scope_and_retention_cannot_be_relabelled(tmp_path):
    _,p,raw=setup_trial(tmp_path/'scope.db')
    raw['parcels'][0]['pnu']='4145010100100010002'
    with pytest.raises(GeometryError,match='선택 필지'):preview(TrialLayoutInput(**raw),p)
    raw['sources'][0]['retention']='USER_OWNED'
    with pytest.raises(GeometryError) as e:preview(TrialLayoutInput(**raw),p)
    assert e.value.code=='TRIAL_TRANSIENT_SOURCE'


def test_current_plan_filters_builtin_area_and_storeys(tmp_path):
    _,p,raw=setup_trial(tmp_path/'conditions.db')
    p['planning_brief']={'id':'fixture-brief','sha256':'f'*64,'is_current':True,'status':'CONDITIONAL',
                         'effective':{'maximum_exclusive_area_m2':60,'mix_policy':'UNCONSTRAINED'}}
    original=copy.deepcopy(p)
    result=preview(TrialLayoutInput(**raw),p)
    assert result['candidates']
    assert {t['version_id'] for t in result['domain']['templates']}=={'trial_test59_pair'}
    assert all(row['unit_counts'].get('84',0)==0 for row in result['candidates'])
    assert p==original
    p['planning_brief']['effective']['maximum_storeys']=1
    with pytest.raises(GeometryError) as e:preview(TrialLayoutInput(**raw),p)
    assert e.value.code=='SEARCH_EMPTY_COMPATIBLE_LIBRARY'


def test_narrow_site_no_candidate_does_not_claim_infeasible(tmp_path):
    _,p,raw=setup_trial(tmp_path/'tiny.db')
    raw['parcels'][0]['geometry']=json.loads(json.dumps(mapping(box(0,0,1,1))))
    result=preview(TrialLayoutInput(**raw),p)
    assert result['status']=='NO_TRIAL_FOUND' and result['candidates']==[]
    assert result['optimality_claim'] is None and result['domain']['infeasibility_claim'] is None


def test_ordinary_real_library_still_rejects_synthetic_template(tmp_path):
    store,p,_=setup_trial(tmp_path/'normal.db')
    client=TestClient(create_app(store.path))
    packet=json.loads((Path(__file__).resolve().parents[1]/'app/static/test-library/test59_pair.json').read_text(encoding='utf-8'))
    result=client.post(f"/api/projects/{p['id']}/library/versions",json={'expected_revision':p['revision'],**packet})
    assert result.status_code in (409,422)
    assert client.get(f"/api/projects/{p['id']}/library/versions").json()==[]
