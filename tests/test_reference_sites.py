import copy,json
from concurrent.futures import ThreadPoolExecutor
import pytest
from fastapi.testclient import TestClient
from app.export_store import ExportStore,ResumeInput
from app.models import ProjectCreate,ProjectUpdate
from app.main import create_app
from app.geometry import GeometryError
from app.reference_sites import install,load_case


def test_new_official_reference_preserves_original_and_engine_unknowns(tmp_path):
    s=ExportStore(tmp_path/'p.db')
    original=s.create(ProjectCreate(name='사용자 기존 대지',input_address='예제시 합성동'))
    with s.connect() as db:before=db.execute('SELECT body FROM projects WHERE id=?',(original['id'],)).fetchone()[0]
    result=install(s,'wangsuk-a2');p=result['project'];c=p['reference_conditions']['case']
    assert result['created'] and p['data_class']=='REAL'
    assert p['site']['selected_parcel_ids']==[] and p['site']['project_boundary'] is None and p['site']['site_area_m2'] is None
    assert p['regulatory_status']=='UNKNOWN' and p['regulations']['draft_id'] is None
    assert c['use_in_calculation'] is False and c['boundary_geometry'] is None
    claims={v['key']:v for v in c['claims']}
    assert claims['district_area_m2']['value']==22558
    assert claims['district_planned_units']['value']==620 and claims['supply_total_units']['value']==608
    assert c['target_mix_conflict']['status']=='CONFLICT_WITH_PUBLISHED_PLAN'
    with s.connect() as db:assert db.execute('SELECT body FROM projects WHERE id=?',(original['id'],)).fetchone()[0]==before
    repeated=install(s,'wangsuk-a2');assert not repeated['created'] and repeated['project']==p


def test_install_is_atomic_and_concurrent_idempotent(tmp_path):
    s=ExportStore(tmp_path/'p.db')
    with ThreadPoolExecutor(max_workers=3) as pool:results=list(pool.map(lambda _:install(s,'wangsuk-a2'),range(3)))
    assert len({r['project']['id'] for r in results})==1 and sum(r['created'] for r in results)==1
    assert len(s.list())==1


def test_changed_address_is_not_overwritten_by_reference_install(tmp_path):
    s=ExportStore(tmp_path/'p.db');p=install(s,'wangsuk-a2')['project']
    changed=s.update(p['id'],ProjectUpdate(name='다른 대지로 편집',input_address='사용자의 새 주소',expected_revision=p['revision']))
    fresh=install(s,'wangsuk-a2')['project']
    assert fresh['id']!=p['id'] and s.get(p['id'])==changed


def test_reference_api_and_safe_resume_preserve_facts_not_approval(tmp_path):
    db=tmp_path/'p.db'
    with TestClient(create_app(db)) as c:
        r=c.post('/api/reference-sites/wangsuk-a2/projects');assert r.status_code==200
        p=r.json()['project'];assert c.get('/api/projects/'+p['id']).json()==p
        assert c.post('/api/reference-sites/not-a-case/projects').status_code==422
        workflow=c.get('/api/projects/'+p['id']+'/workflow').json();assert not workflow['actual_case_ready']
        assert workflow['steps'][0]['state']=='RECORDED' and workflow['first_action']=='BOUNDARY'
    s=ExportStore(db);archive=s.resume_archive(p['id']);dest=ExportStore(tmp_path/'other.db')
    dest.restore_archive(ResumeInput(archive=archive,expected_data_class='REAL'))
    restored=dest.get(p['id']);assert restored['reference_conditions']==p['reference_conditions']
    assert restored['site']['project_boundary'] is None and restored['regulatory_status']=='UNKNOWN'


@pytest.mark.parametrize('change',['missing_source','no_locator','approval','geometry'])
def test_reference_claims_cannot_promote_unknown_or_drop_provenance(tmp_path,monkeypatch,change):
    import app.reference_sites as mod
    case=copy.deepcopy(load_case('wangsuk-a2'))
    if change=='missing_source':case['claims'][1]['source_ids']=[]
    elif change=='no_locator':case['sources'][0]['locator']=''
    elif change=='approval':case['claims'][1]['use_in_calculation']=True
    else:case['boundary_geometry']={'type':'Point','coordinates':[127,37]}
    p=tmp_path/'case.json';p.write_text(json.dumps(case),encoding='utf-8');monkeypatch.setitem(mod.CASES,'wangsuk-a2',p)
    with pytest.raises(GeometryError):load_case('wangsuk-a2')
