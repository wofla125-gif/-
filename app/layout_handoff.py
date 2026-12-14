"""Export a saved site's reviewed inputs for the independent layout program."""
import json
import os
from datetime import date
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal
from pydantic import Field
from .models import PNU, StrictInput
from .geometry import GeometryError, canonical_hash, fingerprint
from .height_measurement import budget
from .real_rules import validate_record
from .store import ConflictError


class ParcelLookup(StrictInput):
    pnu: PNU
    found: list[Literal['COVERAGE','FAR','HEIGHT','BOUNDARY_SETBACK','DAYLIGHT_BOUNDARY','NORTH_SUNLIGHT','BUILDING_SEPARATION']] = Field(max_length=7)


class SendRequest(StrictInput):
    reference_date: date
    expected_revision: int = Field(ge=1)
    lookup_parcels: list[ParcelLookup] | None = Field(default=None, max_length=100)
    failed_parcels: int = Field(default=0, ge=0, le=100)


def send(store, project_id, request):
    packet = prepare(store, project_id, request.expected_revision, request.reference_date.isoformat())
    if request.lookup_parcels is not None:
        project = store.get(project_id)
        if (project['revision'] != request.expected_revision or
                any(row.pnu not in project['site']['selected_parcel_ids'] for row in request.lookup_parcels)):
            raise ConflictError()
        packet['lookup'] = {'parcels': [row.model_dump() for row in request.lookup_parcels],
                            'failed_parcels': request.failed_parcels}
    folder = Path(os.environ['LOCALAPPDATA']) / 'SitePlanningWorkspace' / 'layout-handoff'
    folder.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=folder, delete=False) as tmp:
        path = Path(tmp.name)
    try:
        path.write_text(json.dumps(packet, ensure_ascii=False, allow_nan=False), encoding='utf-8')
        path.replace(folder/'selected-site.json')
    finally:
        path.unlink(missing_ok=True)
    return {'name': packet['name'], 'issues': packet['issues']}


def translate(decision):
    kind, value = decision['kind'], decision['value']
    if not decision['calculation_enabled']:
        return None, '적용 범위·예외 등 검토 미완료'
    if kind == 'BOUNDARY_SETBACK':
        return ('SETBACK', 'm', 'OUTLINE_TO_SITE_BOUNDARY', value), None
    if kind == 'STOREYS' and value >= 1:
        return ('FLOOR_COUNT', 'storey', 'ALL_LEDGER_STOREY_COUNT', value), None
    if kind == 'HEIGHT':
        height = budget(decision)
        if height['can_evaluate_placed_height'] and height['available_profile_height_m'] >= 0:
            return ('HEIGHT', 'm', 'LOCAL_DATUM_TO_TOP', height['available_profile_height_m']), None
        return None, '높이 기준면과 배치 기준고 또는 가용 높이 검토 필요'
    if kind in ('FAR', 'COVERAGE', 'AREA_POLICY'):
        return None, '주동 산입면적 원장과 면적 정책 대조 필요'
    return None, '독립 동배치의 측정 방식과 별도 대조 필요'


def prepare(store, project_id, revision, reference_date):
    p = store.get(project_id)
    if revision != p['revision']:
        raise ConflictError()
    if p['data_class'] != 'REAL':
        raise GeometryError('SITE_CLASS', '저장된 실제 대지를 선택하세요.')
    site = p['site']
    issues = []
    result = {'format': 'site-layout-handoff-1', 'name': p['name'], 'revision': revision,
              'project_id': project_id, 'reference_date': reference_date, 'issues': issues,
              'reviewed_limits': [], 'layout_input': None}
    boundary = None
    if site.get('boundary_is_current') and site.get('boundary_status') == 'GEOMETRY_REVIEWED':
        b = store.get_version(project_id, site['boundary_version_id'])
        if (b.get('sha256') != canonical_hash({k: v for k, v in b.items() if k != 'sha256'})
                or b.get('project_id') != project_id or b.get('input_fingerprint') != fingerprint(p)):
            raise GeometryError('BOUNDARY_BINDING', '저장된 사업경계와 현재 선택 필지를 다시 대조하세요.', 409)
        if b['status'] == 'GEOMETRY_REVIEWED' and b['retention']['can_persist'] and b['data_class'] == 'REAL':
            boundary = b
    if not boundary:
        issues.append('선택 필지의 검토된 사업경계가 필요합니다.')
    ruleset = p.get('real_rules')
    if ruleset and ruleset['reference_date'] != reference_date:
        issues.append('저장된 계산조건과 화면의 법규 검토 기준일이 다릅니다.')
        ruleset = None
    if not ruleset:
        issues.append('현재 필지와 기준일에 연결된 적용 규칙이 없습니다.')
    if not ruleset or not ruleset['regulatory_site_area_m2']:
        issues.append('건폐율·용적률 산정에 사용할 대지면적이 미정입니다.')
    if not boundary:
        return result

    local = boundary['local']
    site_id = f"{project_id}/{boundary['id']}"
    bundle = None
    if ruleset:
        validate_record(ruleset)
        rules = []
        for index, d in enumerate(ruleset['decisions']):
            converted, reason = translate(d)
            result['reviewed_limits'].append({'kind': d['kind'], 'value': d['value'], 'unit': d['unit'],
                                             'reference': d['source']['reference'], 'clause': d['clause'],
                                             'applied': bool(converted), 'reason': reason})
            if not converted:
                continue
            kind, unit, measurement, value = converted
            rules.append({'id': f"site-{d['kind']}-{index}", 'kind': kind, 'unit': unit,
                          'measurement': measurement, 'value': value, 'obligation': 'REQUIRED',
                          'applicability': 'CONFIRMED_INPUT', 'applicability_reason': d['applicability_review'],
                          'exceptions': 'NONE_CONFIRMED', 'exception_note': d['exception_review'],
                          'scope': {'site_id': site_id}, 'as_of': reference_date,
                          'effective_from': d['effective_from'], 'effective_until': d['effective_to'],
                          'source': {'reference': d['source']['reference'], 'page_or_clause': d['clause'],
                                     'reviewed_by': d['reviewer'], 'basis': 'SUPPLIED_REVIEWED_CONDITION'}})
        def numbers(v):
            if isinstance(v, (list, tuple)):
                return [numbers(x) for x in v]
            return 0.0 if v == 0 else float(v)
        geometry = local['geometry']
        bundle = {'version_id': ruleset['sha256'], 'site_id': site_id, 'as_of': reference_date,
                  'site_geometry_sha256': canonical_hash({'type': geometry['type'], 'coordinates': numbers(geometry['coordinates'])}),
                  'site_area_m2': ruleset['regulatory_site_area_m2'], 'site_area_reason': ruleset['area_basis_review'],
                  'rules': rules, 'supplier': '규모검토 · 저장된 대지별 검토 조건'}
    result['layout_input'] = {
        'name': p['name'][:150], 'site_id': site_id, 'site': local['geometry'], 'site_basis': 'USER_SUPPLIED_PLANNING',
        'site_source_note': f"규모검토 사업경계 v{boundary['version']} · {boundary['sha256']}",
        'origin_reference': {**{k: local[k] for k in ('crs','origin','unit','axis_order','rotation_deg')},
                             'reviewed_limits': result['reviewed_limits'], 'issues': issues, 'reference_date': reference_date},
        'rule_bundle': bundle, 'max_buildings': 12, 'rotation_mode': 'LOCAL', 'angles_deg': [0, 45],
        'constraints': {'basis': 'USER_PLANNING_INPUT', 'source_note': '규모검토에서 전달된 기준일의 검토 조건'},
    }
    return result
