"""Owned synthetic wall/volume fixtures; no legal/site/DB/API evidence is used."""
import copy
import json
import math

import pytest
from shapely import affinity
from shapely.geometry import LineString, Polygon, box, mapping
from shapely.geometry.polygon import orient

from app.building_separation import (
    SeparationPolicy, evaluate_building_separation, evaluate_prepared_pair, prepare_building,
)


def plan(geometry=None, daylight='north', ident='P', side_roles=False):
    geometry = box(0., 0., 10., 10.) if geometry is None else geometry
    polygon = orient(geometry, sign=1.)
    faces = []
    for ring_index, ring in enumerate([polygon.exterior, *polygon.interiors]):
        for index, (a, b) in enumerate(zip(list(ring.coords)[:-1], list(ring.coords)[1:])):
            dx, dy = b[0]-a[0], b[1]-a[1]
            length = math.hypot(dx, dy)
            normal = [dy/length, -dx/length]
            name = 'north' if normal[1] > .99 else 'south' if normal[1] < -.99 else 'east' if normal[0] > .99 else 'west' if normal[0] < -.99 else f'diagonal{index}'
            face = {'id': f'{name}_{ring_index}_{index}', 'points': [list(a), list(b)],
                    'kind': 'PRIMARY_DAYLIGHT' if name == daylight else 'OPAQUE',
                    'outward_normal': normal}
            if side_roles:
                face.update(role='SIDE' if name in ('east', 'west') else 'MAIN',
                            classification_verified=True,
                            daylight_window_area_ge_0_5_m2=name == daylight)
            faces.append(face)
    return {'id': ident, 'outline': mapping(geometry), 'facades': faces}


def building(ident='A', x=0., y=0., height=30., angle=0., plans=None, floors=None, **kwargs):
    plans = [plan()] if plans is None else plans
    floors = [{'floor_no': i+1, 'kind': 'RESIDENTIAL', 'plan_id': plans[0]['id'],
               'elevation_m': float(i*3), 'height_m': min(3., height-i*3)}
              for i in range(math.ceil(height/3))] if floors is None else floors
    return {'id': ident, 'template': {'unit': 'm', 'axis_order': 'xy', 'reference_point': [0., 0.],
                                     'plans': plans, 'floors': floors},
            'placement': {'x_m': x, 'y_m': y, 'rotation_deg': angle, 'base_elevation_m': 0.}, **kwargs}


def daylight_checks(result, source='A'):
    return [c for c in result['checks'] if c['rule'] == 'DAYLIGHT_PERPENDICULAR_HEIGHT'
            and c['source_building_id'] == source and c['measured_distance_m'] is not None]


def policy(**kwargs):
    return SeparationPolicy(daylight_height_ratio=kwargs.pop('daylight_height_ratio', .5),
                            profile='SYNTHETIC_CONDITIONAL', **kwargs)


def test_distance_is_directed_full_wall_normal_and_uses_both_building_part_heights():
    result = evaluate_building_separation([building(), building('B', y=20., height=9.)], policy())
    checks = daylight_checks(result)
    assert len(checks) == 1
    check = checks[0]
    assert check['measured_distance_m'] == pytest.approx(10.)
    assert check['required_distance_m'] == pytest.approx(15.)
    assert check['model_status'] == 'FAIL'
    assert result['model_status'] == 'FAIL'
    assert result['legal_status'] == check['legal_status'] == 'UNKNOWN'
    assert check['source_height_m'] == 30.
    assert check['target_height_m'] == 9.
    assert check['height_basis'] == 'MAX_SOURCE_WALL_AND_TARGET_FLOOR_PART'
    assert check['height_interpretation'] == 'MOLEG_21_0403'
    assert check['source_floor_nos'] == list(range(1, 11))
    assert 'LOWER_BUILDING_B_UNREVIEWED' in result['unresolved_exceptions']
    json.dumps(result, allow_nan=False)


def test_higher_opaque_target_height_controls_distance_from_lower_daylight_wall():
    first=building(height=9.)
    second=building('B',y=20.,height=30.,plans=[plan(daylight=None)])
    result=evaluate_building_separation([first,second],policy())
    check=daylight_checks(result)[0]
    assert check['source_height_m']==9. and check['target_height_m']==30.
    assert check['measured_distance_m']==10. and check['required_distance_m']==15.
    assert check['model_status']==result['model_status']=='FAIL'
    assert check['legal_status']==result['legal_status']=='UNKNOWN'
    assert not daylight_checks(result,'B')
    assert result['version']=='facade-separation-2'


def test_target_setback_uses_each_opaque_part_own_height_and_distance():
    lower=plan(daylight=None,ident='LOWER')
    upper=plan(box(0.,5.,10.,10.),daylight=None,ident='UPPER')
    floors=[{'floor_no':1,'plan_id':'LOWER','elevation_m':0.,'height_m':9.},
            {'floor_no':2,'plan_id':'UPPER','elevation_m':9.,'height_m':21.}]
    second=building('B',y=20.,plans=[lower,upper],floors=floors)
    checks=daylight_checks(evaluate_building_separation([building(height=9.),second],policy()))
    assert sorted((c['target_height_m'],c['measured_distance_m'],c['required_distance_m'])
                  for c in checks)==[(9.,10.,4.5),(30.,15.,15.)]
    assert all(c['model_status']=='PASS' for c in checks)
    assert {tuple(c['target_plan_ids']) for c in checks}=={('LOWER',),('UPPER',)}


def test_target_setback_tall_part_inside_normal_strip_can_fail_independently():
    lower=plan(daylight=None,ident='LOWER')
    upper=plan(box(8.,5.,10.,10.),daylight=None,ident='UPPER')
    floors=[{'floor_no':1,'plan_id':'LOWER','elevation_m':0.,'height_m':9.},
            {'floor_no':2,'plan_id':'UPPER','elevation_m':9.,'height_m':24.}]
    second=building('B',y=20.,plans=[lower,upper],floors=floors)
    result=evaluate_building_separation([building(height=9.),second],policy())
    checks=daylight_checks(result)
    upper_check=next(c for c in checks if c['target_plan_ids']==['UPPER'])
    lower_check=next(c for c in checks if c['target_plan_ids']==['LOWER'])
    assert upper_check['measured_distance_m']==15.
    assert upper_check['required_distance_m']==16.5 and upper_check['model_status']=='FAIL'
    assert lower_check['required_distance_m']==4.5 and lower_check['model_status']=='PASS'
    assert result['model_status']=='FAIL'


def test_tall_target_part_outside_daylight_wall_normal_strip_does_not_control_nearer_part():
    lower=plan(box(0.,0.,20.,10.),daylight=None,ident='LOWER')
    upper=plan(box(11.,0.,20.,10.),daylight=None,ident='UPPER')
    floors=[{'floor_no':1,'plan_id':'LOWER','elevation_m':0.,'height_m':9.},
            {'floor_no':2,'plan_id':'UPPER','elevation_m':9.,'height_m':51.}]
    second=building('B',y=20.,plans=[lower,upper],floors=floors)
    result=evaluate_building_separation([building(height=9.),second],policy())
    checks=daylight_checks(result)
    assert len(checks)==1 and checks[0]['target_height_m']==9.
    assert checks[0]['required_distance_m']==4.5 and checks[0]['model_status']=='PASS'
    upper_check=next(c for c in result['checks'] if c.get('source_building_id')=='A'
                     and c.get('target_plan_ids')==['UPPER'])
    assert upper_check['model_status']=='NOT_APPLICABLE'


def test_identical_target_footprints_merge_to_highest_part_height():
    lower=plan(daylight=None,ident='LOWER')
    upper=plan(daylight=None,ident='UPPER')
    floors=[{'floor_no':1,'plan_id':'LOWER','elevation_m':0.,'height_m':9.},
            {'floor_no':2,'plan_id':'UPPER','elevation_m':9.,'height_m':21.}]
    second=building('B',y=20.,plans=[lower,upper],floors=floors)
    prepared=prepare_building(second)
    assert len(prepared.footprints)==1 and prepared.footprints[0].top_m==30.
    checks=daylight_checks(evaluate_building_separation([building(height=9.),prepared],policy()))
    assert len(checks)==1 and checks[0]['target_height_m']==30.
    assert checks[0]['target_floor_nos']==[1,2] and checks[0]['target_plan_ids']==['LOWER','UPPER']
    assert checks[0]['model_status']=='FAIL'


def test_generation_broadphase_bound_includes_higher_opaque_target():
    from app import separation_bridge as bridge
    from app.geometry import canonical_hash
    raws=[building(height=9.)['template'],building(height=30.,plans=[plan(daylight=None)])['template']]
    versions=[{'id':name,'sha256':canonical_hash(raw),'input':raw} for name,raw in zip(('low','high'),raws)]
    profile={'profile':'OWNED_HEIGHT_PAIR','daylight_height_ratio':.5,'reference_date':'2026-10-29',
             'sources':[{'reference':'owned-asymmetric-height-regression'}]}
    profile['sha256']=canonical_hash(profile)
    prepared={'trial_separation_profile':profile,'bank':{row['id']:{'row':row} for row in versions}}
    first={'id':'a','template_version_id':'low','x_m':0.,'y_m':0.,'rotation_deg':0.,'base_elevation_m':0.}
    second={'id':'b','template_version_id':'high','x_m':0.,'y_m':20.,'rotation_deg':0.,'base_elevation_m':0.}
    assert bridge.pair_fails(first,[second],prepared) is True
    assert prepared['_separation_generation_stats']['broadphase_skips']==0


@pytest.mark.parametrize('angle', [17., 90., 143., 273.])
def test_rigid_rotation_equivariance(angle):
    radians = math.radians(angle)
    first, second = building(angle=angle), building('B', x=-20*math.sin(radians), y=20*math.cos(radians), angle=angle)
    check = daylight_checks(evaluate_building_separation([first, second], policy()))[0]
    assert check['measured_distance_m'] == pytest.approx(10., abs=1e-8)
    assert check['required_distance_m'] == 15.
    assert check['model_status'] == 'FAIL'
    source, target = check['geometry_witness']['coordinates']
    line = LineString(check['wall_geometry']['coordinates'])
    normal_line = LineString([source, target])
    a, b = list(line.coords)
    assert (b[0]-a[0])*(target[0]-source[0])+(b[1]-a[1])*(target[1]-source[1]) == pytest.approx(0., abs=1e-7)
    assert normal_line.length == pytest.approx(10.)


def test_perpendicular_measurement_is_not_the_shortest_euclidean_gap():
    triangle = Polygon([(11., 11.), (20., 20.), (9., 20.)])
    first, second = building(), building('B', plans=[plan(triangle, daylight=None)])
    check = daylight_checks(evaluate_building_separation([first, second], policy(daylight_height_ratio=.1)))[0]
    assert check['measured_distance_m'] == pytest.approx(5.5)
    assert box(0., 0., 10., 10.).distance(triangle) == pytest.approx(math.sqrt(2))
    assert check['required_distance_m'] == 3.
    assert check['model_status'] == 'PASS'


def test_close_lateral_building_is_not_a_daylight_radius_violation():
    result = evaluate_building_separation([building(), building('B', x=11.)], policy())
    assert not daylight_checks(result)
    assert result['model_status'] == 'UNKNOWN'
    assert not any(c['model_status'] == 'FAIL' for c in result['checks'])
    assert result['legal_status'] == 'UNKNOWN'


def test_small_window_segment_classifies_the_whole_containing_collinear_wall():
    polygon = Polygon([(0., 0.), (10., 0.), (10., 10.), (7., 10.), (0., 10.), (0., 0.)])
    first = building(plans=[plan(polygon, daylight=None)])
    faces = first['template']['plans'][0]['facades']
    faces[:] = [face for face in faces if not face['id'].startswith('north')]
    faces.append({'id': 'tiny_window', 'points': [[0., 10.], [1., 10.]],
                  'kind': 'PRIMARY_DAYLIGHT', 'outward_normal': [0., 1.]})
    second = building('B', x=8., y=20., plans=[plan(box(0., 0., 1., 1.), daylight=None)])
    check = daylight_checks(evaluate_building_separation([first, second], policy()))[0]
    assert check['measured_distance_m'] == 10.
    assert LineString(check['wall_geometry']['coordinates']).length == 10.
    assert check['source_opening_ids'] == ['tiny_window']
    assert check['model_status'] == 'FAIL'


def test_stepback_uses_each_section_height_and_distance_not_global_maximum_radius():
    lower, upper = plan(ident='LOWER'), plan(box(0., 0., 10., 5.), ident='UPPER')
    floors = [{'floor_no': 1, 'plan_id': 'LOWER', 'elevation_m': 0., 'height_m': 10.},
              {'floor_no': 2, 'plan_id': 'UPPER', 'elevation_m': 10., 'height_m': 20.}]
    first = building(plans=[lower, upper], floors=floors)
    assert not any('SAME_BUILDING_' in issue for issue in prepare_building(first).issues)
    checks = daylight_checks(evaluate_building_separation([first, building('B', y=20., height=9.)], policy()))
    assert sorted((c['source_height_m'], c['measured_distance_m'], c['required_distance_m']) for c in checks) == [(10., 10., 5.), (30., 15., 15.)]
    assert all(c['model_status'] == 'PASS' for c in checks)


def test_upper_collinear_section_uses_maximum_section_height_even_without_upper_window():
    lower, upper = plan(ident='LOWER'), plan(box(2., 0., 8., 10.), daylight=None, ident='UPPER')
    floors = [{'floor_no': 1, 'plan_id': 'LOWER', 'elevation_m': 0., 'height_m': 10.},
              {'floor_no': 2, 'plan_id': 'UPPER', 'elevation_m': 10., 'height_m': 20.}]
    result = evaluate_building_separation([building(plans=[lower, upper], floors=floors), building('B', y=20.)], policy())
    upper_checks = [c for c in daylight_checks(result) if c['source_height_m'] == 30.]
    assert upper_checks and upper_checks[0]['required_distance_m'] == 15.
    assert upper_checks[0]['model_status'] == 'FAIL'


@pytest.mark.parametrize('geometry', [
    Polygon([(0., 0.), (20., 0.), (20., 20.), (0., 20.)], holes=[[(5., 5.), (15., 5.), (15., 15.), (5., 15.)]]),
    Polygon([(0., 0.), (12., 0.), (12., 12.), (8., 12.), (8., 4.), (4., 4.), (4., 12.), (0., 12.)]),
])
def test_same_building_holes_or_self_facing_parts_remain_unknown(geometry):
    first = building(plans=[plan(geometry, daylight=None)])
    prepared = prepare_building(first)
    assert any('SAME_BUILDING_' in issue for issue in prepared.issues)
    result = evaluate_building_separation([prepared], policy())
    assert result['model_status'] == result['legal_status'] == 'UNKNOWN'


@pytest.mark.parametrize('x', [9., 10.])
def test_overlap_and_touch_never_pass(x):
    result = evaluate_building_separation([building(), building('B', x=x)], policy())
    collision = [c for c in result['checks'] if c['rule'] == 'GEOMETRIC_COLLISION']
    assert collision[0]['measured_distance_m'] == 0.
    assert result['model_status'] == 'FAIL'
    assert result['legal_status'] == 'UNKNOWN'


def test_missing_ratio_is_unknown_but_unknown_window_size_still_uses_general_a():
    first, second = building(), building('B', y=20.)
    missing = evaluate_building_separation([first, second], policy(daylight_height_ratio=None))
    assert missing['model_status'] == 'UNKNOWN'
    assert daylight_checks(missing)[0]['required_distance_m'] is None
    for face in first['template']['plans'][0]['facades']:
        if face['kind'] == 'PRIMARY_DAYLIGHT':
            face['kind'] = 'OTHER_WINDOW'
    window = evaluate_building_separation([first, second], policy())
    assert window['model_status'] == 'FAIL'
    assert daylight_checks(window)[0]['source_daylight_window_area_ge_0_5_m2'] is None
    assert daylight_checks(window)[0]['source_opening_presence']=='PRESENT'
    assert window['legal_status']=='UNKNOWN'


@pytest.mark.parametrize('window_kind',['PRIMARY_DAYLIGHT','OTHER_WINDOW'])
def test_small_window_cannot_be_reclassified_as_opaque_side_or_use_four_eight_metre_relaxation(window_kind):
    first=building(plans=[plan(daylight=None,side_roles=True)])
    for face in first['template']['plans'][0]['facades']:
        if face['id'].startswith('east'):
            face.update(kind=window_kind,role='SIDE',classification_verified=True,
                        daylight_window_area_ge_0_5_m2=False)
    second=building('B',x=20.,plans=[plan(daylight=None,side_roles=True)])
    prepared=prepare_building(first)
    wall=next(w for w in prepared.walls if w.opening_ids)
    assert wall.kind=='DAYLIGHT' and wall.role is None
    assert wall.opening_presence=='PRESENT' and wall.daylight_window_area_ge_0_5_m2 is False
    assert 'OPENING_PRESENT_SIDE_ROLE_CONFLICT' in wall.reasons
    result=evaluate_building_separation([prepared,second],policy(side_to_side_m=4.,no_daylight_to_side_m=8.))
    check=daylight_checks(result)[0]
    assert check['measured_distance_m']==10. and check['required_distance_m']==15.
    assert check['model_status']==result['model_status']=='FAIL'
    assert check['legal_status']==result['legal_status']=='UNKNOWN'
    assert check['opening_interpretation']=='MOLEG_21_0590_CONDITIONAL_GENERAL_A'
    assert 'SMALL_OPENING_TO_SIDE_D_UNREVIEWED_GENERAL_A_MODEL' in check['unresolved_reasons']
    assert not any(c['rule'] in ('SIDE_TO_SIDE','NO_DAYLIGHT_TO_SIDE') for c in result['checks'])


def test_two_opposed_small_windows_keep_general_a_on_both_sides():
    first=building()
    second=building('B',x=10.,y=30.,angle=180.)
    for raw in (first,second):
        for face in raw['template']['plans'][0]['facades']:
            if face['kind']=='PRIMARY_DAYLIGHT':
                face.update(daylight_window_area_ge_0_5_m2=False,classification_verified=True)
    result=evaluate_building_separation([first,second],policy(side_to_side_m=4.,no_daylight_to_side_m=8.))
    checks=daylight_checks(result)+daylight_checks(result,'B')
    assert len(checks)==2 and all(c['model_status']=='FAIL' for c in checks)
    assert all(c['measured_distance_m']==pytest.approx(10.) and c['required_distance_m']==15. for c in checks)
    assert all(c['source_opening_presence']=='PRESENT' for c in checks)


def test_opaque_is_not_inferred_as_sidewall_and_metadata_is_namespaced():
    first, second = building(), building('B', x=12.)
    unclassified = evaluate_building_separation([first, second], policy(side_to_side_m=4., no_daylight_to_side_m=8.))
    assert unclassified['model_status'] == 'UNKNOWN'
    assert not any(c['rule'] in ('SIDE_TO_SIDE', 'NO_DAYLIGHT_TO_SIDE') for c in unclassified['checks'])
    for raw in (first, second):
        raw['wall_metadata'] = {'P:'+face['id']: {'role': 'SIDE', 'classification_verified': True,
                                                'daylight_window_area_ge_0_5_m2': False}
                                for face in raw['template']['plans'][0]['facades']
                                if face['id'].startswith(('east', 'west'))}
    explicit = evaluate_building_separation([first, second], policy(side_to_side_m=4., no_daylight_to_side_m=8.))
    checks = [c for c in explicit['checks'] if c['rule'] == 'SIDE_TO_SIDE']
    assert checks and checks[0]['measured_distance_m'] == 2.
    assert checks[0]['required_distance_m'] == 4.
    assert explicit['model_status'] == 'FAIL'


def test_no_daylight_main_wall_against_explicit_sidewall_uses_eight_policy_only_when_supplied():
    first = building(plans=[plan(daylight=None)])
    second = building('B', x=15., plans=[plan(daylight=None, side_roles=True)])
    result = evaluate_building_separation([first, second], policy(no_daylight_to_side_m=8., side_to_side_m=4.))
    checks = [c for c in result['checks'] if c['rule'] == 'NO_DAYLIGHT_TO_SIDE']
    assert checks and checks[0]['measured_distance_m'] == 5.
    assert checks[0]['required_distance_m'] == 8.
    assert result['model_status'] == 'FAIL'
    no_distance = evaluate_building_separation([first, second], policy())
    assert no_distance['model_status'] == 'UNKNOWN'


def test_diagonal_nearest_corner_does_not_establish_a_four_metre_sidewall_rule():
    first, second = building(), building('B', x=13., y=12.)
    for raw in (first, second):
        for face in raw['template']['plans'][0]['facades']:
            face.update(kind='OPAQUE', role='SIDE', classification_verified=True,
                        daylight_window_area_ge_0_5_m2=False)
    result = evaluate_building_separation([first, second], policy(side_to_side_m=4., no_daylight_to_side_m=8.))
    assert prepare_building(first).footprint.distance(prepare_building(second).footprint) == pytest.approx(math.sqrt(13))
    assert not any(c['model_status'] == 'FAIL' for c in result['checks'])
    assert not any(c['rule'] in ('SIDE_TO_SIDE', 'NO_DAYLIGHT_TO_SIDE') for c in result['checks'])


def test_explicit_parallel_sidewalls_with_enough_distance_can_pass_only_model():
    first = building(plans=[plan(side_roles=True)])
    second = building('B', x=15., plans=[plan(side_roles=True)])
    result = evaluate_building_separation([first, second], policy(side_to_side_m=4., no_daylight_to_side_m=8.))
    assert result['model_status'] == 'PASS'
    assert result['legal_status'] == 'UNKNOWN'
    assert all(c['required_distance_m'] == 4. for c in result['checks'] if c['rule'] == 'SIDE_TO_SIDE')


def test_courtyard_side_exposure_scope_cannot_create_a_hard_side_rule_failure():
    courtyard = Polygon([(0., 0.), (30., 0.), (30., 30.), (0., 30.)],
                        holes=[[(5., 5.), (25., 5.), (25., 25.), (5., 25.)]])
    first = building(plans=[plan(courtyard, daylight=None, side_roles=True)])
    second = building('B', x=32., plans=[plan(daylight=None, side_roles=True)])
    result = evaluate_building_separation([first, second], policy(side_to_side_m=4., no_daylight_to_side_m=8.))
    side_checks = [c for c in result['checks'] if c['rule'] in ('SIDE_TO_SIDE', 'NO_DAYLIGHT_TO_SIDE')]
    assert side_checks and all(c['model_status'] == 'UNKNOWN' for c in side_checks)
    assert result['model_status'] == 'UNKNOWN'
    assert 'SIDE_WALL_EXPOSURE_SCOPE_UNRESOLVED' in result['unresolved_reasons']


def test_reference_point_rigid_transform_matches_p04_contract():
    packets = [building('A'), building('B', y=20.)]
    for raw in packets:
        raw['template']['reference_point'] = [105., 105.]
        p = raw['template']['plans'][0]
        p['outline'] = mapping(affinity.translate(box(0., 0., 10., 10.), 100., 100.))
        for face in p['facades']:
            face['points'] = [[x+100., y+100.] for x, y in face['points']]
    result = evaluate_building_separation(packets, policy())
    assert daylight_checks(result)[0]['measured_distance_m'] == 10.
    assert prepare_building(packets[0]).footprint.bounds == (-5., -5., 5., 5.)


def test_corner_only_projection_is_unknown_instead_of_pass_or_radius_fail():
    second = building('B', x=10., y=20.)
    checks = daylight_checks(evaluate_building_separation([building(), second], policy()))
    assert checks and checks[0]['model_status'] == 'UNKNOWN'
    assert 'NORMAL_PROJECTION_CORNER_TANGENCY_UNRESOLVED' in checks[0]['unresolved_reasons']


def test_prepared_pair_early_exit_keeps_disposition_and_inputs_are_immutable():
    first, second = building(), building('B', y=20.)
    before = copy.deepcopy([first, second])
    a, b = prepare_building(first), prepare_building(second)
    assert len(a.footprints) == 1 and len(a.walls) == 4
    full = evaluate_prepared_pair(a, b, policy())
    early = evaluate_prepared_pair(a, b, policy(), stop_on_failure=True)
    compact = evaluate_prepared_pair(a, b, policy(), include_checks=False, stop_on_failure=True)
    assert full['model_status'] == early['model_status'] == compact['model_status'] == 'FAIL'
    assert full['complete'] is True and early['complete'] is False
    assert compact['checks'] == [] and compact['check_count'] > 0
    assert before == [first, second]


@pytest.mark.parametrize('mutation', [
    lambda raw: raw['template']['floors'][0].update(height_m=None),
    lambda raw: raw['template'].update(unit='degree'),
    lambda raw: raw['placement'].update(x_m=float('inf')),
    lambda raw: raw['placement'].update(base_elevation_m=None),
])
def test_incomplete_inputs_never_create_a_model_pass(mutation):
    first = building()
    mutation(first)
    result = evaluate_building_separation([first, building('B', y=40.)], policy())
    assert result['model_status'] == result['legal_status'] == 'UNKNOWN'


def test_unverified_legal_metadata_does_not_become_verified_from_model_pass():
    first, second = building(plans=[plan(side_roles=True)]), building('B', y=40., plans=[plan(side_roles=True)])
    result = evaluate_building_separation([first, second], policy())
    assert daylight_checks(result)[0]['model_status'] == 'PASS'
    assert result['legal_status'] == 'UNKNOWN'
    assert 'HEIGHT_REFERENCE_UNVERIFIED' in result['unresolved_reasons']


def test_unequal_base_elevations_need_a_separate_relative_ground_contract():
    first, second = building(height_reference_elevation_m=0., height_reference_verified=True), building('B', y=40., height_reference_elevation_m=2., height_reference_verified=True)
    second['placement']['base_elevation_m'] = 2.
    result = evaluate_building_separation([first, second], policy())
    assert result['model_status'] == 'UNKNOWN'
    assert result['legal_status'] == 'UNKNOWN'
    assert 'RELATIVE_GROUND_RULE_UNRESOLVED' in result['unresolved_reasons']
    # Remove unrelated unknown side classifications: relative ground alone
    # must still prevent a model PASS.
    for raw in (first, second):
        raw['template']['plans'][0] = plan(side_roles=True)
    assert evaluate_building_separation([first, second], policy())['model_status'] == 'UNKNOWN'


def test_applied_lower_building_or_sunlight_exceptions_are_not_silently_used():
    result = evaluate_building_separation([building(), building('B', y=20., height=9.)], policy(
        exception_applicability={'LOWER_BUILDING_B': 'APPLIES', 'CONTINUOUS_SUNLIGHT_ALTERNATIVE': 'APPLIES'}))
    assert result['model_status'] == 'FAIL'
    assert result['legal_status'] == 'UNKNOWN'
    assert 'LOWER_BUILDING_B_UNIMPLEMENTED' in result['unresolved_exceptions']
    assert 'CONTINUOUS_SUNLIGHT_ALTERNATIVE_UNIMPLEMENTED' in result['unresolved_exceptions']
