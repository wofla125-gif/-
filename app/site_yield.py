"""Project-bound, in-memory housing yield preview on the selected site."""
import json
import os
import subprocess
from datetime import date
from pathlib import Path
from pydantic import Field
from .geometry import GeometryError, evaluate_boundary
from .layout_handoff import prepare
from .models import BoundaryInput, StrictInput
from .site_distance import HeightBand
from .design_orientation import north_at
from shapely.geometry import shape
from shapely.affinity import translate

ENGINE = Path(__file__).resolve().parents[1] / '동배치_독립'


class YieldRequest(StrictInput):
    expected_revision: int = Field(ge=1)
    reference_date: date
    boundary: BoundaryInput | None = None
    stamp_id: str = Field(min_length=1, max_length=100)
    residential_floors: int = Field(ge=1, le=100)
    floor_height_m: float = Field(gt=0, le=30, allow_inf_nan=False)
    lower_m: float = Field(ge=0, le=30, allow_inf_nan=False)
    roof_m: float = Field(ge=0, le=30, allow_inf_nan=False)
    height_limit_m: float | None = Field(default=None, ge=0, le=1000, allow_inf_nan=False)
    footprint_pct: float | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    far_pct: float | None = Field(default=None, ge=0, le=3000, allow_inf_nan=False)
    gap_m: float | None = Field(default=None, ge=0, le=1000, allow_inf_nan=False)
    setback_m: float | None = Field(default=None, ge=0, le=1000, allow_inf_nan=False)
    max_buildings: int = Field(ge=1, le=12)
    daylight_ratio: float | None = Field(default=None, gt=0, le=100, allow_inf_nan=False)
    separation_ratio: float | None = Field(default=None, gt=0, le=100, allow_inf_nan=False)
    north_bands: list[HeightBand] | None = Field(default=None, min_length=1, max_length=10)
    direct_caps_absent: bool = False
    height_search_no_cap_found: bool = False


def stamps():
    library = json.loads((ENGINE/'layout/data/library.json').read_text('utf-8-sig'))
    return [{'id': t['id'], 'label': t['label'], 'units': t['units_per_typical_floor']} for t in library['templates']]


def calculate(store, source, pid, request):
    when = request.reference_date.isoformat()
    packet = prepare(store, pid, request.expected_revision, when)
    project = store.get(pid)
    if project['revision'] != request.expected_revision:
        from .store import ConflictError
        raise ConflictError()
    inp = packet['layout_input']
    if inp:
        for decision in (project.get('real_rules') or {}).get('decisions', []):
            if not inp['rule_bundle'] or not decision['calculation_enabled']:
                continue
            if decision['kind']=='STOREYS' and decision['value']==0:
                return {'candidate':None, 'reason':'검토된 최고층수가 0층이어서 주거층을 배치할 수 없습니다.'}
            if decision['kind']=='HEIGHT' and decision.get('policy'):
                from .height_measurement import budget
                if budget(decision)['available_profile_height_m']<=0:
                    return {'candidate':None, 'reason':'검토된 높이 기준면과 계획 기준고에서 가용 높이가 없습니다.'}
    if inp is None:
        boundary = request.boundary
        if boundary is None:
            parcels = []
            for pnu in project['site']['selected_parcel_ids']:
                feature = source.parcel_by_pnu(pnu)
                parcels.append(dict(id=pnu, pnu=pnu, source_id='map', geometry=feature['geometry']))
            if not parcels:
                raise GeometryError('EMPTY_SITE', '사업 필지를 먼저 선택하세요.')
            boundary = BoundaryInput(expected_revision=request.expected_revision,
                coordinates=dict(format='GEOJSON_WGS84', crs='EPSG:4326', unit='degree', axis_order='xy'),
                sources=[dict(id='map', title='선택 필지 지적도', provider='VWorld', reference='https://www.vworld.kr',
                              acquired_on=date.today(), retention='TRANSIENT_ONLY', rights_basis='일시 열람')],
                parcels=parcels, change_reason='선택 필지 세대수 계산')
        local = evaluate_boundary(boundary, project)['local']
        geometry = local['geometry']
        inp = dict(site_id=pid, name=project['name'][:150], site=geometry, site_basis='USER_SUPPLIED_PLANNING',
                   origin_reference={k:local[k] for k in ('origin','crs')},
                   site_source_note='선택 필지 지도 경계 · 도로 및 제외지 별도 검토',
                   constraints=dict(basis='USER_PLANNING_INPUT', source_note='화면에 입력한 계획 가정'))
    ref=inp['origin_reference']
    projected=translate(shape(inp['site']), *ref['origin'])
    inp['north_xy']=north_at(projected,ref['crs'])
    if request.north_bands:
        limits=[b.upper_height_m for b in request.north_bands]
        if limits[-1] is not None or any(h is None for h in limits[:-1]) or limits[:-1]!=sorted(set(limits[:-1])):
            raise GeometryError('NORTH_BANDS','정북일조 높이 구간의 순서와 마지막 구간을 확인하세요.')
    settings=request.model_dump(mode='json', exclude={'boundary'})
    settings['has_direct_cap']=any(d['kind'] in ('HEIGHT','STOREYS') and d['calculation_enabled'] for d in
        (project.get('real_rules') or {}).get('decisions',[]) if (project.get('real_rules') or {}).get('reference_date')==when)
    payload = dict(input=inp, settings=settings)
    python = ENGINE / ('.venv/Scripts/python.exe' if os.name=='nt' else '.venv/bin/python')
    try:
        result = subprocess.run([str(python), '-B', str(ENGINE/'yield_preview.py')], input=json.dumps(payload).encode(),
            capture_output=True, timeout=90, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),
            env={k:v for k,v in os.environ.items() if k.upper() in {'PATH','SYSTEMROOT','TEMP','TMP','WINDIR','LOCALAPPDATA','USERPROFILE'}})
    except (OSError, subprocess.TimeoutExpired):
        raise GeometryError('LAYOUT_RUNTIME', '동배치 계산기를 실행하지 못했거나 계산 시간이 초과됐습니다.', 503) from None
    if result.returncode:
        raise GeometryError('LAYOUT_INPUT', '동배치 입력을 처리하지 못했습니다. 주동과 층·높이 조건을 확인하세요.')
    return {**json.loads(result.stdout), 'boundary_basis': inp['site_source_note'], 'reviewed_limits':packet['reviewed_limits']}
