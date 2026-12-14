"""Memory-only REAL-site contract using invented coordinates and bundled P04 inputs.

No provider, live project, database, worker or persistence API is called here.
REAL denotes the contract under test; these coordinates are an owned test fixture.
"""
import copy
import json
from pathlib import Path

import pytest
from shapely import affinity
from shapely.geometry import box, shape

from app.building_library import TemplateInput, evaluate_template
from app.business_scope import business_scope
from app.evaluation import EvaluationInput, TestContext as Context, evaluate
from app.geometry import GeometryError, canonical_hash, fingerprint
from app.layout_search import advance, initial_state, prepare
from app.search_domain import build_search_domain


ORIGIN = (200000., 550000.)


def seal(value):
    value['sha256'] = canonical_hash({k: v for k, v in value.items() if k != 'sha256'})
    return value


def geo(geometry):
    return json.loads(json.dumps(geometry.__geo_interface__))


def inputs(site=None):
    project = {
        'id': 'transient-engine-project', 'revision': 1, 'data_class': 'REAL',
        'name': '현재 필지 일시 시험 계약', 'input_address': '직접 작성 기하 계약 시험',
        'business_scope': business_scope(),
        'site': {'selected_parcel_ids': ['4145010100100010001'],
                 'boundary_version_id': 'transient-engine-boundary',
                 'boundary_is_current': True, 'site_area_m2': None},
        'regulations': {'draft_id': None, 'is_current': False},
        'library': {'selected_version_ids': ['builtin-test59'],
                    'selection_sha256': 'fixture-library', 'integer_policy': None},
    }
    raw = json.loads((Path(__file__).resolve().parents[1]/'app/static/test-library/test59_pair.json').read_text(encoding='utf-8'))
    row = evaluate_template(TemplateInput(expected_revision=1, **raw),
                            {**project, 'data_class': 'SYNTHETIC_TEST'})
    row.update(id='builtin-test59', project_id=project['id'])
    seal(row)
    boundary = {
        'object_type': 'TransientTrialBoundary', 'id': 'transient-engine-boundary',
        'project_id': project['id'], 'input_fingerprint': fingerprint(project),
        'data_class': 'REAL', 'status': 'CONDITIONAL_GEOMETRY', 'scope_status': 'CONFIRMED',
        'retention': {'can_persist': False, 'mode': 'TRANSIENT_ONLY'},
        'provider_provenance': {'provider': 'fixture-provider', 'retention': 'TRANSIENT_ONLY'},
        'calculation': {'unit': 'm', 'axis_order': 'xy', 'crs': 'EPSG:5186',
                        'geometry': geo(site if site is not None else box(*ORIGIN, ORIGIN[0]+200., ORIGIN[1]+200.))},
        'warnings': ['직접 작성 기하 계약 시험이며 실제 필지 자료가 아님'],
    }
    return project, [row], seal(boundary)


def evaluation(project, versions, *, positions=None, context=None):
    return EvaluationInput(
        expected_revision=project['revision'], candidate_key='trial-candidate',
        name='현재 필지 합성 시험', data_class=project['data_class'], unit='m', axis_order='xy',
        placements=[{'id': f'b{i}', 'template_version_id': versions[0]['id'],
                     'x_m': float(x), 'y_m': float(y), 'rotation_deg': 0.}
                    for i, (x, y) in enumerate(positions or [ORIGIN])],
        test_context=context, change_reason='보관하지 않는 일시 기하 계약 검수')


def assert_temporary(result):
    assert result['can_persist'] is False
    assert result['retention'] == {'can_persist': False, 'mode': 'TRANSIENT_ONLY'}
    assert result['mode'] == 'TRANSIENT_ONLY'
    assert result['actual_site_verified'] is False
    assert result['regulatory_status'] == result['legal_status'] == 'UNKNOWN'
    assert result['data_class'] == 'REAL'
    assert result['template_data_class'] == 'SYNTHETIC_TEST'
    assert result['can_generate_suitable_actual_candidate'] is False


def test_memory_only_domain_prepare_and_search_use_common_engines_without_mutation():
    project, versions, boundary = inputs()
    before = copy.deepcopy((project, versions, boundary))
    result = build_search_domain(project, versions, boundary, transient_trial=True)
    assert result['status'] == 'READY_CONDITIONAL_GEOMETRY'
    assert_temporary(result['receipt'])
    assert result['receipt']['inputs']['site_source']['origin'] == 'CURRENT_TRANSIENT_BOUNDARY'
    data = result['search_input']
    assert data.test_context is None
    assert data.data_class == 'REAL'
    prepared = prepare(data, project, versions, boundary, transient_trial=True)
    state = advance(data, initial_state(data, prepared), prepared, project, versions,
                    boundary, 3, transient_trial=True)
    assert state['evaluations'] > 0
    assert not state['archives']['verified']
    assert state['archives']['conditional']
    assert all(row['actual_suitability'] is False for row in state['archives']['conditional'])
    assert (project, versions, boundary) == before


def test_evaluation_recomputes_p04_and_keeps_real_site_and_unknown_law():
    project, versions, boundary = inputs()
    # Declared stored totals are untrusted even on this temporary path.
    versions[0]['totals']['unit_count'] = 99999
    seal(versions[0])
    result = evaluate(evaluation(project, versions), project, versions, boundary, transient_trial=True)
    assert_temporary(result)
    assert result['status'] == 'UNKNOWN'
    assert result['ledger']['total_units'] != 99999
    assert shape(result['display']['site']).equals(shape(boundary['calculation']['geometry']))
    checks = {row['rule_id']: row for row in result['checks']}
    assert checks['CONTAINMENT']['status'] == checks['COLLISION']['status'] == 'PASS'
    assert checks['USE_ELIGIBILITY']['status'] == checks['PARKING_DEMAND']['status'] == 'UNKNOWN'
    assert result['ledger']['regulatory_site_area_m2'] is None
    assert result['ledger']['actual_valid_parking_capacity'] is None


def test_default_paths_keep_rejecting_real_and_synthetic_mixture():
    project, versions, boundary = inputs()
    with pytest.raises(GeometryError) as error:
        build_search_domain(project, versions, boundary)
    assert error.value.code == 'AUTO_DOMAIN_BOUNDARY_RETENTION'
    data = evaluation(project, versions).model_copy(update={'name': '자료 구분 회귀'})
    with pytest.raises(GeometryError) as error:
        evaluate(data, project, versions)
    assert error.value.code == 'TEMPLATE_CLASS'
    with pytest.raises(GeometryError) as error:
        evaluate(data, project, versions, boundary)
    assert error.value.code == 'TRANSIENT_TRIAL_REQUIRED'
    normal = copy.deepcopy(boundary)
    normal.update(object_type='BoundaryVersion', retention={'can_persist': True})
    seal(normal)
    with pytest.raises(GeometryError) as error:
        build_search_domain(project, versions, normal)
    assert error.value.code == 'LIBRARY_DATA_CLASS'


@pytest.mark.parametrize('change', [
    {'object_type': 'BoundaryVersion'}, {'data_class': 'SYNTHETIC_TEST'},
    {'retention': {'can_persist': True, 'mode': 'TRANSIENT_ONLY'}},
    {'retention': {'can_persist': False, 'mode': 'USER_OWNED'}},
    {'retention': {'can_persist': 0, 'mode': 'TRANSIENT_ONLY'}},
    {'scope_status': 'UNKNOWN'}, {'project_id': 'other-project'},
    {'input_fingerprint': 'other-fingerprint'},
])
def test_trial_contract_rejects_persistent_relabelled_or_stale_boundary(change):
    project, versions, boundary = inputs()
    boundary.update(change)
    seal(boundary)
    with pytest.raises(GeometryError):
        build_search_domain(project, versions, boundary, transient_trial=True)
    with pytest.raises(GeometryError):
        evaluate(evaluation(project, versions), project, versions, boundary, transient_trial=True)


def test_trial_requires_real_current_boundary_and_no_test_context():
    project, versions, boundary = inputs()
    project['data_class'] = 'SYNTHETIC_TEST'
    with pytest.raises(GeometryError) as error:
        build_search_domain(project, versions, boundary, transient_trial=True)
    assert error.value.code == 'TRANSIENT_TRIAL_CLASS'
    project['data_class'] = 'REAL'
    context = Context(data_class='SYNTHETIC_TEST', coordinate_system='LOCAL_METRE',
                      source=versions[0]['input']['source'], site_geometry=geo(box(0, 0, 20, 20)))
    with pytest.raises(GeometryError) as error:
        evaluate(evaluation(project, versions, context=context), project, versions, boundary, transient_trial=True)
    assert error.value.code == 'TRANSIENT_TRIAL_CLASS'
    with pytest.raises(GeometryError):
        build_search_domain(project, versions, boundary, test_context=context.model_dump(mode='json'), transient_trial=True)
    project['site']['boundary_is_current'] = False
    with pytest.raises(GeometryError):
        build_search_domain(project, versions, boundary, transient_trial=True)


def test_trial_rejects_real_template_and_revalidates_raw_packet():
    project, versions, boundary = inputs()
    versions[0]['data_class'] = 'REAL'
    seal(versions[0])
    with pytest.raises(GeometryError) as error:
        evaluate(evaluation(project, versions), project, versions, boundary, transient_trial=True)
    assert error.value.code == 'TEMPLATE_CLASS'
    with pytest.raises(GeometryError) as error:
        build_search_domain(project, versions, boundary, transient_trial=True)
    assert error.value.code == 'TEMPLATE_CLASS'
    versions[0]['data_class'] = 'SYNTHETIC_TEST'
    versions[0]['input']['source']['data_class'] = 'REAL'
    seal(versions[0])
    with pytest.raises(GeometryError) as error:
        evaluate(evaluation(project, versions), project, versions, boundary, transient_trial=True)
    assert error.value.code == 'LIBRARY_DATA_CLASS'


def test_holes_and_overlapping_buildings_still_fail_independent_evaluation():
    project, versions, boundary = inputs()
    local = shape(versions[0]['input']['plans'][0]['outline'])
    centre = local.representative_point()
    hole = box(centre.x-.25, centre.y-.25, centre.x+.25, centre.y+.25)
    site = shape(boundary['calculation']['geometry']).difference(affinity.translate(hole, *ORIGIN))
    boundary['calculation']['geometry'] = geo(site)
    seal(boundary)
    result = evaluate(evaluation(project, versions), project, versions, boundary, transient_trial=True)
    assert result['status'] == 'FAIL'
    assert next(row for row in result['checks'] if row['rule_id'] == 'CONTAINMENT')['status'] == 'FAIL'
    project, versions, boundary = inputs()
    result = evaluate(evaluation(project, versions, positions=[ORIGIN, (ORIGIN[0]+1., ORIGIN[1]+1.)]),
                      project, versions, boundary, transient_trial=True)
    assert result['status'] == 'FAIL'
    assert next(row for row in result['checks'] if row['rule_id'] == 'COLLISION')['status'] == 'FAIL'


def test_current_planning_conditions_filter_trial_library_without_changing_scope():
    project, versions, boundary = inputs()
    project['planning_brief'] = {'id': 'current-brief', 'sha256': 'current-brief-hash',
                                 'status': 'CONDITIONAL', 'is_current': True,
                                 'effective': {'allowed_type_labels': ['84']}}
    with pytest.raises(GeometryError) as error:
        build_search_domain(project, versions, boundary, transient_trial=True)
    assert error.value.code == 'SEARCH_EMPTY_COMPATIBLE_LIBRARY'
    result = evaluate(evaluation(project, versions), project, versions, boundary, transient_trial=True)
    assert next(row for row in result['checks'] if row['rule_id'] == 'PLANNING_UNIT_TYPES')['status'] == 'FAIL'


def test_each_search_stage_requires_explicit_internal_trial_flag():
    project, versions, boundary = inputs()
    data = build_search_domain(project, versions, boundary, transient_trial=True)['search_input']
    with pytest.raises(GeometryError) as error:
        prepare(data, project, versions, boundary)
    assert error.value.code == 'TRANSIENT_TRIAL_REQUIRED'
    prepared = prepare(data, project, versions, boundary, transient_trial=True)
    with pytest.raises(GeometryError) as error:
        advance(data, initial_state(data, prepared), prepared, project, versions, boundary, 1)
    assert error.value.code == 'TRANSIENT_TRIAL_REQUIRED'
    boundary['retention']['can_persist'] = True
    seal(boundary)
    with pytest.raises(GeometryError) as error:
        advance(data, initial_state(data, prepared), prepared, project, versions, boundary, 0, transient_trial=True)
    assert error.value.code == 'TRANSIENT_TRIAL_RETENTION'
