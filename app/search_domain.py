"""Construct a first finite P06 domain from current owned geometry and P04 inputs.

This module only proposes reference-point positions. P05 remains the independent
judge. Generation provenance is returned separately; SearchInput stays unchanged.
No sampled-domain failure is a proof about the continuous or statutory problem.
"""
import copy
import math
from decimal import Decimal

from shapely import affinity
from shapely.ops import unary_union
from shapely.prepared import prep

from .building_library import (POLICY as LIBRARY_POLICY, TemplateInput,
                               evaluate_template, planning_conditions)
from .evaluation import TestContext, dependencies, _transient_trial_project
from .geometry import GeometryError, _geometry, canonical_hash, fingerprint
from .layout_search import POLICY as SEARCH_POLICY, SearchInput


POLICY = {
    'version': 'automatic-search-domain-1',
    'anchor_limit': 200,
    'option_group_limit': 256,
    'candidate_test_limit': 24000,
    'proposal_limit_per_group': 160,
    'axis_sample_limit': 10,
    'ring_point_sample_limit': 16,
    'footprint_point_sample_limit': 8,
    'minimum_nominal_step_m': .5,
    'coordinate_rounding_decimal_places': 8,
    'mode': 'CONDITIONAL_GEOMETRY_ONLY',
}


def fail(code, message, status=409):
    raise GeometryError(code, message, status)


def _sample(values, limit):
    """Include both ends, with deterministic evenly spaced indices."""
    if len(values) <= limit:
        return list(values)
    if limit == 1:
        return [values[0]]
    return [values[round(i*(len(values)-1)/(limit-1))] for i in range(limit)]


def _parts(geometry):
    if geometry.is_empty:
        return []
    if geometry.geom_type == 'Polygon':
        return [geometry]
    if not hasattr(geometry, 'geoms'):
        return []
    return [part for child in geometry.geoms for part in _parts(child)
            if part.geom_type == 'Polygon' and part.area > 0]


def _polygon(value):
    return _geometry(value, [0])[0]


def _point(point):
    return tuple(float(round(v, POLICY['coordinate_rounding_decimal_places'])) or 0.
                 for v in point)


def _rings(geometry):
    return [ring for part in _parts(geometry)
            for ring in [part.exterior, *part.interiors]]


def _axis(lo, hi, step):
    if hi < lo:
        return [], {'nominal_step_m': step, 'actual_max_step_m': None,
                    'requested_count': 0, 'sampled_count': 0, 'coarsened': False}
    requested = max(1, math.ceil((hi-lo)/step)+1)
    count = min(requested, POLICY['axis_sample_limit'])
    values = [lo] if count == 1 else [lo+(hi-lo)*i/(count-1) for i in range(count)]
    return values, {'nominal_step_m': step,
                    'actual_max_step_m': (hi-lo)/(count-1) if count > 1 else 0.,
                    'requested_count': requested, 'sampled_count': count,
                    'coarsened': requested > count}


def _proposals(region, footprint):
    """Interior, near-boundary and contact samples, in reference-point coordinates.

    Unlike a site bounding-box grid, offsets use each rotated template's entire
    used-floor envelope. Contacts also find some narrow and oblique placements.
    The contacts are a bounded sample, not a configuration-space completeness proof.
    """
    sx0, sy0, sx1, sy1 = region.bounds
    fx0, fy0, fx1, fy1 = footprint.bounds
    step = max(POLICY['minimum_nominal_step_m'], min(fx1-fx0, fy1-fy0)/2)
    xs, xres = _axis(sx0-fx0, sx1-fx1, step)
    ys, yres = _axis(sy0-fy0, sy1-fy1, step)
    probes = []
    if xs and ys:
        # Corner/centre contacts precede a dense grid, so coarsening does not
        # remove every exact fit in a thin rectangular component.
        for x in sorted({xs[0], xs[-1], (xs[0]+xs[-1])/2}):
            for y in sorted({ys[0], ys[-1], (ys[0]+ys[-1])/2}):
                probes.append((x, y))
    centre = footprint.centroid
    representative = region.representative_point()
    probes.extend([(representative.x-centre.x, representative.y-centre.y),
                   (region.centroid.x-centre.x, region.centroid.y-centre.y)])
    border = [(float(x), float(y)) for ring in _rings(region)
              for x, y in list(ring.coords)[:-1]]
    local = [(float(x), float(y)) for ring in _rings(footprint)
             for x, y in list(ring.coords)[:-1]]
    border_sample = _sample(border, POLICY['ring_point_sample_limit'])
    local_sample = _sample(local, POLICY['footprint_point_sample_limit'])
    contacts = [(x-u, y-v) for x, y in border_sample for u, v in local_sample]
    edge_midpoints = [((a[0]+b[0])/2, (a[1]+b[1])/2)
                      for ring in _rings(region)
                      for a, b in zip(list(ring.coords), list(ring.coords)[1:])]
    contacts.extend((x-centre.x, y-centre.y)
                    for x, y in _sample(edge_midpoints, 16))
    probes.extend(_sample(contacts, 64))
    probes.extend((x, y) for y in ys for x in xs)
    unique = list(dict.fromkeys(_point(p) for p in probes))
    selected = _sample(unique, POLICY['proposal_limit_per_group'])
    return selected, {
        'x_resolution': xres, 'y_resolution': yres,
        'boundary_vertices': len(border), 'sampled_boundary_vertices': len(border_sample),
        'footprint_vertices': len(local), 'sampled_footprint_vertices': len(local_sample),
        'generated_proposal_count': len(unique), 'tested_proposal_count': 0,
        'proposal_count_omitted': len(unique)-len(selected),
    }


def _known_test_rule(context, kind):
    if context is None:
        return None
    rows = [rule for rule in context.rules if rule.kind == kind]
    if len(rows) > 1:
        fail('RULE_DUPLICATE', '같은 종류의 시험 규칙이 중복됐습니다.', 422)
    rule = rows[0] if rows else None
    return (float(rule.value) if rule and rule.applicability == 'APPLIES'
            and rule.evidence is not None and rule.value is not None else None)


def _site(project, boundary, context, *, transient_trial=False):
    if transient_trial:
        _transient_trial_project(project, boundary, context)
    if context is not None:
        # Do not turn REAL inputs into a test run, or invent a test site.
        if project['data_class'] != 'SYNTHETIC_TEST':
            fail('TEST_CONTEXT_REAL', '합성 대지·시험 기준은 실제 프로젝트에서 사용할 수 없습니다.', 422)
        if context.source.data_class != 'SYNTHETIC_TEST' or context.source.retention != 'USER_OWNED':
            fail('TEST_SOURCE', '직접 작성·소유한 합성 시험 문맥만 사용할 수 있습니다.', 422)
        if any(word in (context.source.provider+' '+context.source.reference).lower()
               for word in ['vworld', '브이월드', 'eum.go.kr', '토지이음']):
            fail('TEST_SOURCE_PROVIDER', '외부 조회 자료를 소유 시험 도형으로 재표시할 수 없습니다.', 422)
        if not context.site_geometry:
            fail('AUTO_DOMAIN_SITE_REQUIRED', '명시 시험 문맥에 시험 경계가 없습니다.')
        return _polygon(context.site_geometry), {
            'origin': 'EXPLICIT_OWNED_SYNTHETIC_CONTEXT', 'boundary_version_id': None,
            'boundary_sha256': canonical_hash(context.site_geometry),
            'coordinate_system': context.coordinate_system, 'coordinate_unit': 'm',
            'source_accuracy_m': context.source.source_accuracy_m,
            'source_date_known': context.source.as_of is not None,
        }
    site = project['site']
    if not boundary or not site.get('boundary_is_current'):
        fail('AUTO_DOMAIN_SITE_REQUIRED', '현재 입력에 연결된 계산 가능한 소유 사업경계가 필요합니다.')
    if (boundary.get('id') != site.get('boundary_version_id')
            or boundary.get('project_id') != project['id']
            or boundary.get('input_fingerprint') != fingerprint(project)):
        fail('AUTO_DOMAIN_BOUNDARY_STALE', '경계의 프로젝트·선택 필지·입력 버전이 현재 입력과 다릅니다.')
    if canonical_hash({k: v for k, v in boundary.items() if k != 'sha256'}) != boundary.get('sha256'):
        fail('AUTO_DOMAIN_BOUNDARY_HASH', '계산 경계 버전의 무결성을 확인할 수 없습니다.')
    if boundary.get('data_class') != project['data_class']:
        fail('AUTO_DOMAIN_BOUNDARY_CLASS', '실제·시험 경계를 혼합할 수 없습니다.')
    if (boundary.get('status') not in {'GEOMETRY_REVIEWED', 'CONDITIONAL_GEOMETRY'}
            or boundary.get('scope_status') != 'CONFIRMED'):
        fail('AUTO_DOMAIN_BOUNDARY_UNCONFIRMED', '사업범위를 확인한 계산 경계가 필요합니다.')
    if not transient_trial and not boundary.get('retention', {}).get('can_persist'):
        fail('AUTO_DOMAIN_BOUNDARY_RETENTION', '보관 근거가 있는 계산 경계만 탐색 입력으로 연결합니다.')
    coordinate = boundary.get('calculation', {})
    if coordinate.get('unit') != 'm' or coordinate.get('axis_order') != 'xy' or coordinate.get('crs') not in {'EPSG:5186', 'EPSG:5179'}:
        fail('AUTO_DOMAIN_COORDINATES', '투영 미터·xy 계산 좌표 계약이 필요합니다.')
    if tuple(coordinate.get('origin', (0, 0))) != (0, 0) or coordinate.get('rotation_deg', 0) != 0:
        fail('AUTO_DOMAIN_COORDINATES', '계산 경계는 원점·회전을 적용한 투영 절대좌표로 정규화해야 합니다.')
    return _polygon(coordinate['geometry']), {
        'origin': 'CURRENT_TRANSIENT_BOUNDARY' if transient_trial else 'CURRENT_OWNED_BOUNDARY', 'boundary_version_id': boundary['id'],
        'boundary_sha256': boundary['sha256'], 'coordinate_system': coordinate['crs'],
        'coordinate_unit': 'm', 'boundary_status': boundary['status'],
        'boundary_scope_status': boundary['scope_status'],
        'boundary_warning_count': len(boundary.get('warnings', [])),
    }


def _templates(project, versions, requested, conditions, *, transient_trial=False, profile_checks=None):
    if transient_trial and project.get('data_class') != 'REAL':
        fail('TRANSIENT_TRIAL_CLASS', '일시 시험은 실제 대지 위 합성 주동만 사용합니다.', 422)
    template_project = {**project, 'data_class': 'SYNTHETIC_TEST'} if transient_trial else project
    selected = set(project['library']['selected_version_ids'])
    ids = sorted(selected if requested is None else requested)
    if not ids:
        fail('AUTO_DOMAIN_LIBRARY_REQUIRED', '현재 프로젝트에서 선택한 완성 주동이 필요합니다.')
    if len(ids) != len(set(ids)) or len(ids) > 12:
        fail('AUTO_DOMAIN_LIBRARY_LIMIT', '중복 없는 완성 주동을 최대 12종까지 탐색합니다.', 422)
    bank, excluded = [], []
    seen_keys = set()
    for vid in ids:
        row = next((v for v in versions if v['id'] == vid), None)
        if row is None or vid not in selected:
            fail('UNPINNED_TEMPLATE', '현재 프로젝트에 등록·선택한 주동만 자동 탐색합니다.')
        if canonical_hash({k: v for k, v in row.items() if k != 'sha256'}) != row.get('sha256'):
            fail('TEMPLATE_HASH', '주동 버전 무결성을 확인할 수 없습니다.')
        if row.get('policy') != LIBRARY_POLICY:
            fail('TEMPLATE_POLICY', '주동 검토 정책이 달라 재검토가 필요합니다.')
        if transient_trial and row.get('data_class') != 'SYNTHETIC_TEST':
            fail('TEMPLATE_CLASS', '일시 시험에는 합성 시험 주동만 사용할 수 있습니다.', 422)
        checked = (profile_checks or {}).get(row['id']) or evaluate_template(TemplateInput(expected_revision=project['revision'], **row['input']), template_project)
        if not checked['can_use_for_geometry_generation']:
            fail('TEMPLATE_INCOMPLETE', '미완성 주동은 자동 탐색할 수 없습니다.')
        if row.get('project_scope_sha256') != canonical_hash(project['business_scope']):
            fail('TEMPLATE_SCOPE', '주동의 사업범위가 달라 재검토가 필요합니다.')
        if row['template_key'] in seen_keys:
            fail('SEARCH_VERSION_CONFLICT', '동일 주동 키의 여러 버전을 한 탐색에 혼합할 수 없습니다.')
        seen_keys.add(row['template_key'])
        template = checked['input']
        used = {floor['plan_id'] for floor in template['floors']}
        plans = [p for p in template['plans'] if p['id'] in used]
        units = [u for p in plans for u in p['units']]
        incompatible = []
        if conditions is not None:
            if conditions.allowed_type_labels is not None and any(u['type_label'] not in conditions.allowed_type_labels for u in units):
                incompatible.append('PLANNING_UNIT_TYPES')
            if conditions.maximum_exclusive_area_m2 is not None and any(Decimal(str(u['exclusive_area_m2'])) > Decimal(str(conditions.maximum_exclusive_area_m2)) for u in units):
                incompatible.append('PLANNING_EXCLUSIVE_AREA')
            if conditions.maximum_storeys is not None and len(template['floors']) > conditions.maximum_storeys:
                incompatible.append('PLANNING_STOREYS')
        if incompatible:
            excluded.append({'version_id': vid, 'rule_ids': incompatible})
            continue
        local = unary_union([_polygon(p['outline']) for p in plans])
        # Remove the local reference translation BEFORE rotating. An anchor is
        # where the registered reference lands, not the footprint's lower left.
        local = affinity.translate(local, -template['reference_point'][0], -template['reference_point'][1])
        bank.append({'id': vid, 'sha256': row['sha256'], 'local': local,
                     'rotations': sorted(float(a) for a in template['allowed_rotations_deg']),
                     'reference_point': template['reference_point'],
                     'used_plan_ids': sorted(used), 'storeys': len(template['floors'])})
    if not bank:
        fail('SEARCH_EMPTY_COMPATIBLE_LIBRARY', '계획조건과 호환되는 완성 주동이 없습니다. 등록 평면·층을 임의로 바꾸지 않습니다.')
    return bank, excluded


def _select_anchors(groups, limit):
    """Round-robin groups and then farthest points within each sampled group."""
    chosen, used = [], set()
    while len(chosen) < limit:
        added = False
        for group in groups:
            candidates = [point for point in group['feasible'] if point not in used]
            if not candidates:
                continue
            if not chosen:
                point = candidates[0]
            else:
                point = max(candidates, key=lambda p: (min((p[0]-q[0])**2+(p[1]-q[1])**2 for q in chosen), p))
            used.add(point)
            chosen.append(point)
            added = True
            if len(chosen) == limit:
                break
        if not added:
            break
    return sorted(chosen, key=lambda p: (p[1], p[0]))


def build_search_domain(project, versions, boundary=None, *, template_version_ids=None,
                        test_context=None, seed=42, heuristic_profile='BALANCED', transient_trial=False, floor_profiles=None, floor_profile_scope=None):
    """Return ``{status, search_input: SearchInput|None, receipt}`` without writes.

    Normal inputs use the existing create_search/step_search path. An explicitly
    requested transient trial must stay in memory and may never enter that path.
    Keep receipt separate and bind it by search_input_sha256 when storing it. A
    caller must never inject receipt fields into StrictInput or silently replace
    an existing user-authored search domain. No prior run/JSON is read here.
    """
    original_versions=versions
    from .floor_profiles import resolve
    versions,profile_checks=resolve(project,versions,floor_profiles or [])
    context = TestContext.model_validate(test_context) if test_context is not None else None
    conditions = planning_conditions(project)
    if conditions is not None and (project['planning_brief'].get('status') != 'CONDITIONAL'
                                   or project['planning_brief'].get('is_current') is False):
        fail('PLANNING_BRIEF_STALE', '현재 입력에 맞는 계획조건이 필요합니다.')
    if context and context.other_uses:
        fail('SEARCH_OTHER_USE_BINDING', '비주거 공간·동 참조를 고정한 탐색은 아직 지원하지 않습니다.', 422)
    site, source = _site(project, boundary, context, transient_trial=transient_trial)
    if context is not None:
        from .project_archive import privacy
        privacy(context.model_dump(mode='json'), project['data_class'])
    bank, excluded = _templates(project, versions, template_version_ids, conditions, transient_trial=transient_trial,profile_checks=profile_checks)
    if project['data_class']=='REAL':
        from .design_orientation import evaluate as orientation_evaluate,north_at
        north=north_at(site,source['coordinate_system'])
        for template in bank:
            raw=next(v['input'] for v in versions if v['id']==template['id'])
            template['rotations']=[a for a in template['rotations'] if orientation_evaluate(raw,a,north)['status']=='PASS']
            if not template['rotations']:excluded.append({'version_id':template['id'],'rule_ids':['USER_WINDOW_ORIENTATION']})
        bank=[t for t in bank if t['rotations']]
        if not bank:fail('NO_SOUTH_FACING_PROFILE','등록한 회전에서 모든 주거세대의 주채광창이 동·남·서 범위를 만족하는 주동이 없습니다. 북향 세대를 대표 방향으로 숨기지 않습니다.')
    if context and any(abs(v) > 10000 for v in site.bounds):
        fail('EVALUATION_COORDINATES', '합성 로컬 도형의 좌표 범위를 확인하세요.', 422)
    setback = _known_test_rule(context, 'BOUNDARY_SETBACK')
    separation = _known_test_rule(context, 'BUILDING_SEPARATION')
    allowed = site.buffer(-setback) if setback is not None and setback > 0 else site
    if context and context.buildable_geometry:
        allowed = allowed.intersection(_polygon(context.buildable_geometry))
    reserved = [_polygon(facility.geometry) for facility in context.facilities or []] if context else []
    if reserved:
        allowed = allowed.difference(unary_union(reserved))
    parts = sorted(_parts(allowed), key=lambda p: (-p.area, p.bounds, canonical_hash(p.__geo_interface__)))
    angles = sorted({a for template in bank for a in template['rotations']})
    omitted_angles = []
    if len(angles) > 36:
        # Guarantee at least one registered rotation for every selected template.
        chosen = sorted({template['rotations'][0] for template in bank})
        chosen += [a for a in angles if a not in chosen][:36-len(chosen)]
        omitted_angles, angles = sorted(set(angles)-set(chosen)), sorted(chosen)
    options = [(template, angle, affinity.rotate(template['local'], angle, origin=(0, 0)))
               for template in bank for angle in template['rotations'] if angle in angles]
    total_groups = len(parts)*len(options)
    # Components are interleaved with options, preserving multiple footprints
    # before spending the entire proposal budget on any one of them.
    first_options = list(dict.fromkeys(next(i for i, option in enumerate(options) if option[0]['id'] == template['id'])
                                      for template in bank)) if parts else []
    selected_indices = (first_options + [i for i in _sample(range(total_groups), POLICY['option_group_limit'])
                                        if i not in first_options])[:POLICY['option_group_limit']]
    selected_groups = [(index//len(options), index % len(options)) for index in selected_indices]
    groups, tests, rejected = [], 0, {'outside': 0, 'setback': 0, 'reserved': 0, 'coordinate_range': 0}
    prepared_site = prep(allowed)
    for region_index, option_index in selected_groups:
        template, angle, footprint = options[option_index]
        proposals, resolution = _proposals(parts[region_index], footprint)
        feasible = []
        for point in proposals:
            if tests >= POLICY['candidate_test_limit']:
                break
            tests += 1
            resolution['tested_proposal_count'] += 1
            if any(abs(v) > 10000000 for v in point):
                rejected['coordinate_range'] += 1
                continue
            world = affinity.translate(footprint, *point)
            if not prepared_site.covers(world):
                rejected['outside'] += 1
                continue
            # Filtering by the original site/rules mirrors P05; subtraction
            # boundaries may still touch reserved geometry, which P05 forbids.
            if setback is not None and world.distance(site.boundary)+1e-7 < setback:
                rejected['setback'] += 1
                continue
            if any(world.intersects(g) for g in reserved):
                rejected['reserved'] += 1
                continue
            feasible.append(point)
        groups.append({'region_index': region_index, 'template_version_id': template['id'],
                       'rotation_deg': angle, 'feasible': feasible,
                       'proposals_omitted_by_test_budget': len(proposals)-resolution['tested_proposal_count'],
                       **resolution})
        if tests >= POLICY['candidate_test_limit']:
            break
    anchors = _select_anchors(groups, min(POLICY['anchor_limit'], SEARCH_POLICY['anchor_limit']))
    anchor_set = set(anchors)
    valid_points = {point for group in groups for point in group['feasible']}
    region_rows = [{'region_index': i, 'bounds_m': list(region.bounds),
                    'area_m2': region.area, 'hole_count': len(region.interiors),
                    'processed_group_count': sum(g['region_index'] == i for g in groups),
                    'unprocessed_group_count': len(options)-sum(g['region_index'] == i for g in groups),
                    'retained_anchor_count': len({p for g in groups if g['region_index'] == i
                                                  for p in g['feasible'] if p in anchor_set})}
                   for i, region in enumerate(parts)]
    for group in groups:
        group['feasible_proposal_count'] = len(group['feasible'])
        group['retained_anchor_count'] = sum(p in anchor_set for p in group['feasible'])
        group.pop('feasible')
    inputs = {'dependencies': dependencies(project), 'site_source': source,
              'site_geometry_sha256': canonical_hash(site.__geo_interface__),
              'templates': [{'version_id': row['id'], 'sha256': row['sha256']}
                            for row in sorted(original_versions, key=lambda row: row['id'])
                            if row['id'] in (set(template_version_ids) if template_version_ids is not None
                                             else set(project['library']['selected_version_ids']))],
              'requested_template_version_ids': sorted(template_version_ids) if template_version_ids is not None else None,
              'planning_effective': conditions.model_dump(mode='json') if conditions is not None else None,
              'test_context_sha256': canonical_hash(context.model_dump(mode='json')) if context else None,
              'seed': seed, 'heuristic_profile': heuristic_profile, 'policy': copy.deepcopy(POLICY)}
    minimum_area = min(b['local'].area for b in bank)
    area_bound = max(0, math.floor((allowed.area+1e-7)/minimum_area))
    receipt = {
        'object_type': 'AutomaticSearchDomainReceipt', 'policy': copy.deepcopy(POLICY),
        'generation_input_sha256': canonical_hash(inputs), 'inputs': inputs,
        'data_class': project['data_class'], 'mode': 'CONDITIONAL_GEOMETRY_ONLY',
        'actual_site_verified': False, 'can_generate_suitable_actual_candidate': False,
        'regulatory_status': 'UNKNOWN', 'statutory_boundary_setback_m': None,
        'statutory_building_separation_m': None, 'regulatory_site_area_m2': None,
        'actual_parking_policy_status': 'NOT_IMPLEMENTED', 'actual_valid_parking_capacity': None,
        'applied_test_boundary_setback_m': setback, 'applied_test_building_separation_m': separation,
        'excluded_templates': excluded, 'omitted_rotations_deg': omitted_angles,
        'templates': [{'version_id': b['id'], 'sha256': b['sha256'],
                       'reference_point': b['reference_point'], 'used_plan_ids': b['used_plan_ids'],
                       'storeys': b['storeys'], 'allowed_rotations_deg': b['rotations']} for b in bank],
        'site_component_count': len(_parts(site)), 'site_hole_count': sum(len(p.interiors) for p in _parts(site)),
        'geometrically_available_area_m2': allowed.area, 'regions': region_rows,
        'groups_requested': total_groups, 'groups_processed': len(groups),
        'groups_omitted': total_groups-len(groups), 'group_samples': groups,
        'candidate_tests': tests, 'rejected_proposals': rejected,
        'candidate_test_limit_reached': tests >= POLICY['candidate_test_limit'],
        'feasible_unique_anchor_count_before_limit': len(valid_points),
        'anchor_count': len(anchors), 'anchors_omitted_by_limit': len(valid_points)-len(anchors),
        'geometric_area_building_count_upper_bound': area_bound,
        'resource_building_count_cap': 50, 'business_dwelling_target': None,
        'optimality_claim': None, 'infeasibility_claim': None,
        'limits': [
            '모든 사용층 투영·등록 기준점·허용 회전의 유한 표본이며 연속 위치·각도의 완전 탐색이 아닙니다.',
            '공통 위치가 다른 주동/회전에 맞는지는 P05가 다시 검사합니다. 부적합 조합은 후보 목록에 승격하지 않습니다.',
            '분리 영역·홀·오목 경계의 표본 누락과 해상도 축소·위치 한도는 regions/group_samples에 기록합니다.',
            '법정 이격 미정은 null입니다. 기하 포함 위치를 법규상 허용 위치로 해석하지 않습니다.',
            '명시되지 않은 위치에서 더 좋은 배치가 가능할 수 있으며 표본 부재는 실대지 불가능 판정이 아닙니다.',
            'REAL의 RuleSet·산정면적·주차 정책 계약 미구현과 실제 사업·안전 검수는 별도로 남아 있습니다.',
        ],
    }
    if transient_trial:
        receipt.update(transient_trial=True, mode='TRANSIENT_ONLY', can_persist=False,
                       retention={'can_persist':False,'mode':'TRANSIENT_ONLY'},
                       template_data_class='SYNTHETIC_TEST', legal_status='UNKNOWN')
    data = None
    if anchors:
        # 50 is the existing P05/P06 resource cap, not an invented business target.
        data = SearchInput(expected_revision=project['revision'], name='경계·완성 주동 기반 조건부 배치 탐색',
                           data_class=project['data_class'], unit='m', axis_order='xy',
                           template_version_ids=[b['id'] for b in bank], anchors=anchors,
                           rotations_deg=angles, max_buildings=min(50, len(anchors), max(1, area_bound)),
                           strategy='HEURISTIC', heuristic_profile=heuristic_profile, seed=seed,
                           diversity_distance_m=max(.1, min(1000., math.sqrt(minimum_area)/4)),
                           test_context=context,floor_profiles=floor_profiles or [],floor_profile_scope=floor_profile_scope,
                           base_elevation_m=floor_profiles[0]['base_elevation_m'] if floor_profiles else 0.,
                           change_reason='현재 계산 경계·선택 완성 주동·계획조건으로 유한 위치 자동 구성. 실제 법규 적합·최적 확정 아님')
    receipt['search_input_sha256'] = canonical_hash(data.model_dump(mode='json', exclude={'expected_revision'})) if data else None
    receipt['status'] = 'READY_CONDITIONAL_GEOMETRY' if data else 'NO_SAMPLED_PLACEMENT'
    receipt['sha256'] = canonical_hash(receipt)
    return {'status': receipt['status'], 'search_input': data, 'receipt': receipt}
