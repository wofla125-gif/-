import copy,json,math
import pytest
from fastapi.testclient import TestClient
from shapely.geometry import box
from app.design_orientation import evaluate,north_at
from app.height_budget import scenarios
from app.design_readiness import inspect
from app.main import create_app
from app.planning import continue_search
from test_trial_layout import setup_trial,dump


def template(normals):
    return {'plans':[{'id':'P','units':[{'id':str(i)} for i in range(len(normals))],
        'facades':[{'id':'w'+str(i),'kind':'PRIMARY_DAYLIGHT','unit_id':str(i),'outward_normal':n} for i,n in enumerate(normals)]}],
        'floors':[{'kind':'RESIDENTIAL','plan_id':'P','floor_no':1}]}


@pytest.mark.parametrize('angle,status',[(0,'PASS'),(90,'PASS'),(270,'PASS'),(180,'FAIL'),(89.99,'PASS'),(90.01,'FAIL')])
def test_south_window_orientation_with_east_west_endpoints(angle,status):
    assert evaluate(template([[0,-1]]),angle)['status']==status


def test_l_and_y_check_every_dwelling_not_a_building_average():
    corner=template([[0,-1],[1,0]])
    assert evaluate(corner,0)['status']=='PASS'
    assert evaluate(corner,45)['status']=='FAIL'
    assert evaluate(corner,315)['status']=='PASS'
    y=template([[math.cos(math.radians(a)),math.sin(math.radians(a))] for a in [30,150,270]])
    assert all(evaluate(y,a)['status']=='FAIL' for a in range(360))
    assert evaluate(template([[0,-1],[0,1]]),0)['status']=='FAIL'
    assert evaluate(template([[0,-1],[0,1]]),90)['status']=='PASS'


def test_missing_window_direction_or_plan_is_not_a_pass():
    t=template([[0,-1],None]);assert evaluate(t,0)['status']=='UNKNOWN'
    t['plans'][0]['facades']=t['plans'][0]['facades'][:1]
    assert evaluate(t,0)['status']=='UNKNOWN'
    assert evaluate(template([[0,-1]]),0,None)['status']=='UNKNOWN'


def test_geographic_north_is_transformed_not_assumed_grid_north():
    n=north_at(box(210000,550000,210100,550100),'EPSG:5186')
    assert math.hypot(*n)==pytest.approx(1)
    assert abs(n[0])>1e-5 and n[1]>.99
    assert north_at(box(0,0,100,100),'LOCAL_METRE')==(0.,1.)
    assert north_at(None,None) is None


def test_height_budget_uses_lower_floors_and_roof_and_decimal_boundary():
    r=scenarios(75);assert len(r['rows'])==12
    row=next(x for x in r['rows'] if x['lower_storey_heights_m']==[4,4] and x['roof_structure_height_m']==4)
    assert row['body_storeys']==24 and row['physical_top_height_m']==74.7
    assert row['legal_height_m'] is None and row['roof_statutory_storey_count'] is None
    assert all(x['physical_top_height_m']<=75 for x in r['rows'])
    assert all(x['body_storeys']<=10 for x in scenarios(75,10)['rows'])
    assert scenarios(None)['rows']==[] and scenarios(0)['rows']==[]
    assert not scenarios(75)['creates_library_profiles']
    exact=next(x for x in scenarios(74.7)['rows'] if x['lower_storey_heights_m']==[4,4] and x['roof_structure_height_m']==4)
    assert exact['body_storeys']==24


def test_real_auto_search_stops_at_site_rules_even_with_library_missing(tmp_path):
    store,p,_=setup_trial(tmp_path/'no-writes.db');before=dump(store)
    result=continue_search(store,p)
    assert result['status']=='NEEDS_SITE_RULES'
    assert {x['kind'] for x in result['design_readiness']['conditions']} >= {'COVERAGE','FAR','HEIGHT','BOUNDARY_SETBACK','DAYLIGHT_BOUNDARY','NORTH_SUNLIGHT','BUILDING_SEPARATION'}
    assert all(x['value'] is None for x in result['design_readiness']['conditions'])
    client=TestClient(create_app(store.path))
    r=client.get(f'/api/projects/{p["id"]}/planning/design-readiness')
    assert r.status_code==200 and r.json()['can_generate_design'] is False
    assert r.headers['cache-control']=='no-store' and dump(store)==before


def test_checked_scalar_height_never_completes_missing_spatial_rules(tmp_path):
    from test_real_connections import real_fixture,rules_input
    from app.real_rules import save
    s,p,_,_=real_fixture(tmp_path);data=rules_input(p);data.decisions[0].value=75.
    p=save(s,p['id'],data)['project'];r=inspect(p)
    assert next(x for x in r['conditions'] if x['kind']=='HEIGHT')['value']==75
    assert r['height_budget']['rows'] and not r['can_generate_design']
    assert r['review_order_is_legal_priority'] is False


def test_independent_real_evaluation_rejects_north_rotation_and_changes_dependency(tmp_path):
    from test_real_connections import real_fixture,eval_input
    from app.evaluation import evaluate as evaluate_layout,dependencies
    s,p,v,b=real_fixture(tmp_path);data=eval_input(p,v)
    result=evaluate_layout(data,p,[v],b)
    assert next(c for c in result['checks'] if c['rule_id']=='USER_WINDOW_ORIENTATION')['status']=='PASS'
    assert next(c for c in result['checks'] if c['rule_id']=='NORTH_SUNLIGHT')['status']=='UNKNOWN'
    assert 'orientation_policy_sha256' in dependencies(p)
    # Author a new allowed rotation without trusting a cached version hash.
    from app.building_library import evaluate_template,TemplateInput
    from app.geometry import canonical_hash
    raw=copy.deepcopy(v['input']);raw['allowed_rotations_deg']=[0,180]
    revised=evaluate_template(TemplateInput(expected_revision=p['revision'],**raw),p)
    revised.update(id=v['id'],project_id=p['id'],version=2);revised['sha256']=canonical_hash(revised)
    data.placements[0].rotation_deg=180;data.placements[0].x_m=200100.;data.placements[0].y_m=550100.
    result=evaluate_layout(data,p,[revised],b)
    assert next(c for c in result['checks'] if c['rule_id']=='USER_WINDOW_ORIENTATION')['status']=='FAIL'
    assert result['status']=='FAIL'
