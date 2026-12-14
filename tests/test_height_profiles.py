import copy,json
import pytest
from fastapi.testclient import TestClient
from app.height_profiles import preview
from app.real_rules import save
from app.main import create_app
from app.geometry import canonical_hash
from app.building_library import TemplateInput,evaluate_template,LibrarySelection
from test_real_connections import real_fixture,rules_input


def configured(tmp_path,roof=False,height=75.,storeys=None):
    s,p,v,b=real_fixture(tmp_path)
    if roof:
        raw=copy.deepcopy(v['input']);r=copy.deepcopy(next(q for q in raw['plans'] if q['id']=='PILOTIS'));r['id']='ROOF';r['name']='Authored QA roof';raw['plans'].append(r)
        raw['floors'].append(dict(floor_no=4,kind='ROOF',plan_id='ROOF',elevation_m=9.,height_m=3.))
        raw['drawing_review']['original_sha256']=canonical_hash(raw['plans'])
        result=s.save_template(p['id'],p['revision'],evaluate_template(TemplateInput(expected_revision=p['revision'],**raw),p));p=result['project'];v=result['template']
        p=s.select_templates(p['id'],LibrarySelection(expected_revision=p['revision'],version_ids=[v['id']]))
    data=rules_input(p);data.decisions[0].value=height
    if storeys is not None:
        d=data.decisions[0].model_copy(deep=True);d.kind='STOREYS';d.unit='storeys';d.value=storeys;data.decisions.append(d)
    p=save(s,p['id'],data)['project']
    return s,p,v,{d['kind']:d for d in p['real_rules']['decisions'] if d['calculation_enabled']}


def test_source_floor_geometry_is_preserved_and_missing_roof_is_explicit(tmp_path):
    s,p,v,active=configured(tmp_path);before=canonical_hash([p,v]);r=preview(p,[v],active)
    assert len(r['templates'][0]['candidates'])==12
    assert r['templates'][0]['status']=='ROOF_PLAN_REQUIRED'
    row=next(c for c in r['templates'][0]['candidates'] if c['lower_storey_heights_m']==[4,4] and c['roof_structure_height_m']==4)
    assert row['physical_top_height_m']==74.7 and row['body_storeys']==24
    assert row['body_unit_count']==230 and row['floor_ledger'][-1]['plan_id'] is None
    assert row['legal_storeys'] is None and not row['registered_profile'] and not row['plane_geometry_changed']
    assert canonical_hash([p,v])==before and s.get(p['id'])['revision']==p['revision']


def test_existing_roof_and_storey_cap_reserve_roof_segment(tmp_path):
    s,p,v,active=configured(tmp_path,roof=True,storeys=20)
    r=preview(p,[v],active);row=r['templates'][0]
    assert row['status']=='CONDITIONAL_PLAN_COMPLETE'
    assert all(c['physical_segments_including_roof']<=20 and c['body_storeys']<=19 for c in row['candidates'])
    assert all(c['floor_ledger'][-1]['plan_id']=='ROOF' for c in row['candidates'])
    for c in row['candidates']:
        floors=c['floor_ledger']
        for a,b in zip(floors,floors[1:]):assert a['elevation_m']+a['height_m']==pytest.approx(b['elevation_m'])
        assert c['roof_statutory_storey_count'] is None


def test_real_api_has_read_only_floor_ledger_without_new_template(tmp_path):
    s,p,v,active=configured(tmp_path);before=canonical_hash(s.template_versions(p['id']))
    c=TestClient(create_app(s.path));r=c.get(f'/api/projects/{p["id"]}/planning/design-readiness')
    assert r.status_code==200 and r.json()['height_profiles']['templates'][0]['candidates']
    assert not r.json()['can_generate_design'] and r.headers['cache-control']=='no-store'
    assert canonical_hash(s.template_versions(p['id']))==before


@pytest.mark.parametrize('height,storeys',[(0.,None),(75.,0),(75.,1)])
def test_prohibitive_limits_do_not_become_unlimited(tmp_path,height,storeys):
    s,p,v,active=configured(tmp_path,height=height,storeys=storeys)
    assert preview(p,[v],active)['templates'][0]['candidates']==[]


def test_missing_height_corrupt_source_and_tied_typical_plans_do_not_guess(tmp_path):
    s,p,v,active=configured(tmp_path)
    assert preview(p,[v],{})['templates']==[]
    bad=copy.deepcopy(v);bad['input']['floors'][1]['height_m']=99
    assert preview(p,[bad],active)['templates'][0]['missing']==['SOURCE_VERSION_HASH']
    bad=copy.deepcopy(v);raw=bad['input'];second=copy.deepcopy(next(x for x in raw['plans'] if x['id']=='TYPICAL'));second['id']='SECOND';raw['plans'].append(second);raw['floors'][2]['plan_id']='SECOND'
    bad['sha256']=canonical_hash({k:v for k,v in bad.items() if k!='sha256'})
    assert preview(p,[bad],active)['templates'][0]['missing']==['TYPICAL_PLAN_AMBIGUOUS']


def test_model_floor_limit_is_explicit_and_not_statutory(tmp_path):
    s,p,v,active=configured(tmp_path,height=10000.)
    r=preview(p,[v],active)['templates'][0]
    assert r['model_floor_limit_reached'] and all(len(c['floor_ledger'])<=200 for c in r['candidates'])


def test_other_storey_keeps_registered_dwellings_and_checks_their_windows(tmp_path):
    from app.design_orientation import evaluate
    _,project,version,active=configured(tmp_path)
    raw=version['input']
    top=copy.deepcopy(next(p for p in raw['plans'] if p['id']=='TYPICAL'))
    top['id']='SPECIAL'
    raw['plans'].append(top)
    raw['floors'].append(dict(floor_no=4,kind='OTHER',plan_id='SPECIAL',elevation_m=9.,height_m=3.))
    version['sha256']=canonical_hash({k:v for k,v in version.items() if k!='sha256'})
    proposal=preview(project,[version],active)['templates'][0]['candidates'][0]
    plans={p['id']:p for p in raw['plans']}
    schedule=proposal['floor_ledger']
    assert schedule[-2]['plan_id']=='SPECIAL'
    assert proposal['body_unit_count']==sum(len(plans[r['plan_id']]['units']) for r in schedule if r['plan_id'])
    for facade in top['facades']:
        if facade['kind']=='PRIMARY_DAYLIGHT':facade['outward_normal']=[0,1]
    checked=evaluate(raw,0)
    assert checked['status']=='FAIL' and any(r['plan_id']=='SPECIAL' and r['status']=='FAIL' for r in checked['facades'])
