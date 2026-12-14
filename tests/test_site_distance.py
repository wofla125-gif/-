"""Independent synthetic geometry and isolated REAL-contract QA; no user records."""
import copy,math
import pytest
from pydantic import ValidationError
from shapely import affinity
from shapely.geometry import box,LineString,Polygon,mapping
from app.site_distance import DistancePolicy,required_distance,directional_clearance,boundary_checks,evaluate
from app.building_separation import prepare_building
from app.geometry import GeometryError
from test_building_separation import building,plan


def policy(region=None,**kw):
    data=dict(model='FULL_PART_HEIGHT_GENERAL_CASE',ground_model='COMMON_HORIZONTAL_DATUM',reference_elevation_m=0.,
        datum_review='Authored flat QA datum',boundary_review='Authored QA boundary, not legal approval',
        legal_boundary_geometry=mapping(region if region is not None else box(-100,-100,100,100)),
        bands=[dict(upper_height_m=None,minimum_distance_m=0.,height_ratio=.5)])
    data.update(kw);return DistancePolicy(**data)


@pytest.mark.parametrize('height,required',[(0.,1.5),(10.,1.5),(10.0001,5.00005),(30.,15.)])
def test_piecewise_height_uses_inclusive_threshold(height,required):
    p=policy(bands=[dict(upper_height_m=10,minimum_distance_m=1.5,height_ratio=0),dict(upper_height_m=None,minimum_distance_m=0,height_ratio=.5)])
    assert required_distance(p,height)==pytest.approx(required)


def test_contract_rejects_missing_ground_unknown_and_incomplete_or_decreasing_bands():
    base=policy().model_dump()
    for change in [dict(ground_model='SLOPED'),dict(bands=[dict(upper_height_m=10,minimum_distance_m=1,height_ratio=0)]),
                   dict(bands=[dict(upper_height_m=10,minimum_distance_m=10,height_ratio=0),dict(upper_height_m=None,minimum_distance_m=1,height_ratio=0)]),
                   dict(legal_boundary_geometry=mapping(LineString([(0,0),(1,1)])))]:
        with pytest.raises((ValidationError,ValueError)):DistancePolicy(**{**base,**change})


def test_full_wall_finds_off_centre_hole_and_concave_notch():
    line=LineString([(0,10),(10,10)])
    region=box(-10,-10,110,110)
    for restricted in (region.difference(box(1,13,2,14)),region.difference(box(1,13,2,111))):
        result=directional_clearance(line,restricted,(0,1))
        assert result['distance_m']==pytest.approx(3)
        assert result['witness']['coordinates'][0][0]==pytest.approx(1)
    assert directional_clearance(line,region,(0,1))['distance_m']==pytest.approx(100)


def test_oblique_wall_uses_direction_distance_not_euclidean_or_midpoint():
    r=directional_clearance(LineString([(0,0),(10,10)]),box(-20,-20,30,30),(0,1))
    assert r['distance_m']==pytest.approx(20)
    assert r['witness']['coordinates']==[[10.,10.],[10.,30.]]


def test_rigid_rotation_and_projected_translation_preserve_clearance():
    line=LineString([(0,10),(10,10)]);region=box(-10,-10,100,30);angle=37
    rotate=lambda g:affinity.translate(affinity.rotate(g,angle,origin=(0,0)),200000,550000)
    r=directional_clearance(rotate(line),rotate(region),(-math.sin(math.radians(angle)),math.cos(math.radians(angle))))
    assert r['distance_m']==pytest.approx(20,abs=1e-7)


def test_north_and_window_directions_are_independent_and_use_high_parts():
    b=prepare_building(building(height=30,plans=[plan(daylight='south')],height_reference_elevation_m=0.,height_reference_verified=True))
    p=policy(box(-100,-100,100,20))
    north=boundary_checks([b],p,'NORTH_SUNLIGHT','LOCAL_METRE')
    daylight=boundary_checks([b],p,'DAYLIGHT_BOUNDARY','LOCAL_METRE')
    assert north['model_status']=='FAIL' and north['checks'][0]['measured_distance_m']==10
    assert daylight['model_status']=='PASS' and daylight['checks'][0]['measured_distance_m']==100
    assert north['legal_status']==daylight['legal_status']=='UNKNOWN'


def test_stepped_upper_floor_does_not_lend_height_to_nearer_lower_edge():
    b=prepare_building(building(plans=[plan(ident='LOW'),plan(box(0,0,10,5),ident='HIGH')],
        floors=[dict(floor_no=1,kind='RESIDENTIAL',plan_id='LOW',elevation_m=0.,height_m=9.),
                dict(floor_no=2,kind='RESIDENTIAL',plan_id='HIGH',elevation_m=9.,height_m=11.)]))
    r=boundary_checks([b],policy(box(-100,-100,100,16)),'NORTH_SUNLIGHT','LOCAL_METRE')
    assert r['model_status']=='PASS'
    assert sorted((c['part_height_m'],c['measured_distance_m'],c['required_distance_m']) for c in r['checks'])==[(9.,6.,4.5),(20.,11.,10.)]


def test_unknown_window_never_passes_and_known_failure_dominates():
    raw=building(height=30,plans=[plan(daylight='south')]);raw['template']['plans'][0]['facades']=[]
    b=prepare_building(raw)
    assert boundary_checks([b],policy(),'DAYLIGHT_BOUNDARY','LOCAL_METRE')['model_status']=='UNKNOWN'
    assert boundary_checks([b],policy(),'NORTH_SUNLIGHT','UNKNOWN')['model_status']=='UNKNOWN'
    bad=prepare_building(building('bad',height=30,plans=[plan(daylight='south')]))
    assert boundary_checks([b,bad],policy(box(-100,-5,100,100)),'DAYLIGHT_BOUNDARY','LOCAL_METRE')['model_status']=='FAIL'


def distance_decision(p,kind,region):
    from test_real_connections import rules_input
    d=rules_input(p).decisions[0].model_dump(mode='json');d.update(kind=kind,unit='policy',value=None,policy=policy(region).model_dump(mode='json'))
    if kind=='BUILDING_SEPARATION':d['policy']={k:v for k,v in d['policy'].items() if k in ('model','ground_model','reference_elevation_m','datum_review')}|dict(daylight_height_ratio=2.,no_daylight_to_side_m=8.,side_to_side_m=4.)
    return d


def test_real_rules_are_versioned_and_all_distance_checks_reach_p05(tmp_path):
    from test_real_connections import real_fixture,rules_input,eval_input
    from app.real_rules import save
    from app.evaluation import evaluate as p05
    from app.design_readiness import inspect
    s,p,v,b=real_fixture(tmp_path);region=box(200000,550000,200200,550200)
    kinds=['DAYLIGHT_BOUNDARY','NORTH_SUNLIGHT','BUILDING_SEPARATION']
    r=save(s,p['id'],rules_input(p,decisions=[distance_decision(p,k,region) for k in kinds]));p=r['project']
    request=eval_input(p,v);request.placements[0].x_m=200050.;request.placements[0].y_m=550170.
    out=p05(request,p,[v],b)
    checks={c['rule_id']:c for c in out['checks']}
    assert checks['REAL_NORTH_SUNLIGHT']['status']=='FAIL'
    assert checks['REAL_DAYLIGHT_BOUNDARY']['status']=='PASS'
    assert 'NORTH_SUNLIGHT' not in checks and 'DAYLIGHT_BOUNDARY' not in checks
    assert out['status']=='FAIL' and out['regulatory_status']=='UNKNOWN'
    assert out['site_distance_application']['ruleset_sha256']==r['rules']['sha256']
    assert not inspect(p)['can_generate_design']
    assert all(x['status']=='CONDITIONAL_INPUT' for x in inspect(p)['conditions'] if x['kind'] in kinds)
    # Repeat from current raw geometry: a second building 13m away fails 2H=18m.
    request.placements[0].y_m=550050.
    from app.evaluation import Placement
    request.placements.append(Placement(id='b2',template_version_id=v['id'],x_m=200050.,y_m=550010.))
    out=p05(request,p,[v],b)
    assert next(c for c in out['checks'] if c['rule_id']=='REAL_BUILDING_SEPARATION')['status']=='FAIL'


def test_invalid_policy_and_forged_retained_record_fail_closed(tmp_path):
    from test_real_connections import real_fixture,rules_input
    from app.real_rules import preview,validate_record,save
    from app.geometry import canonical_hash
    s,p,_,_=real_fixture(tmp_path);d=distance_decision(p,'NORTH_SUNLIGHT',box(200000,550000,200200,550200))
    d['policy']['ground_model']='SLOPED'
    with pytest.raises(GeometryError):preview(p,rules_input(p,decisions=[d]))
    d['policy']['ground_model']='COMMON_HORIZONTAL_DATUM'
    saved=save(s,p['id'],rules_input(p,decisions=[d]))['rules'];bad=copy.deepcopy(saved)
    bad['decisions'][0]['policy']=None;bad['sha256']=canonical_hash({k:v for k,v in bad.items() if k!='sha256'})
    with pytest.raises(GeometryError):validate_record(bad)


def test_distance_rules_resume_as_history_without_activating(tmp_path):
    from test_real_connections import real_fixture,rules_input
    from app.real_rules import save
    from app.export_store import ExportStore,ResumeInput
    folder=tmp_path/'source';folder.mkdir()
    s,p,_,_=real_fixture(folder);d=distance_decision(p,'NORTH_SUNLIGHT',box(200000,550000,200200,550200))
    record=save(s,p['id'],rules_input(p,decisions=[d]))['rules']
    src=ExportStore(s.path);dst=ExportStore(tmp_path/'restored.db')
    dst.restore_archive(ResumeInput(archive=src.resume_archive(p['id']),expected_data_class='REAL'))
    assert not dst.get(p['id']).get('real_rules')
    with dst.connect() as db:
        import json
        saved=json.loads(db.execute('SELECT body FROM real_rule_versions WHERE id=?',(record['id'],)).fetchone()[0])
    assert saved==record
