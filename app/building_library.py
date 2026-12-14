"""P04 owned floor plans and an explicit floor ledger. This is not a legal evaluator."""
import math
from datetime import date, datetime, timezone, timedelta
from decimal import Decimal
from typing import Annotated, Literal
from urllib.parse import urlsplit, parse_qs

from pydantic import Field, field_validator
from shapely.geometry import Point, LineString, mapping
from shapely.ops import unary_union

from .models import StrictInput, SourceRecord
from .geometry import GeometryError, _geometry, canonical_hash

POLICY = {'version': 'building-library-1', 'unit': 'm', 'axis_order': 'xy',
          'area_abs_m2': 0.01, 'area_relative': 1e-8, 'connection_numeric_m': 0.001,
          'meaning': '수치 대조 기준이며 측량 정확도·피난·법규 완화 기준이 아님', 'mirror': False, 'scale': 1}
ID = Annotated[str, Field(min_length=1, max_length=80, pattern=r'^[A-Za-z0-9_-]+$')]
Number = Annotated[float, Field(strict=True, allow_inf_nan=False, ge=-10000, le=10000)]
XY = tuple[Number, Number]
Area = Annotated[float, Field(strict=True, ge=0, le=1000000, allow_inf_nan=False)]
TypeLabel = Annotated[str, Field(min_length=1, max_length=32, pattern=r'^[A-Za-z0-9][A-Za-z0-9_.-]*$')]


def reference_without_credentials(value):
    if value:
        url = urlsplit(value)
        if url.username or url.password or {k.lower() for k in parse_qs(url.query)} & {'key', 'api_key', 'apikey', 'token', 'access_token', 'oc', 'servicekey', 'authorization'}:
            raise ValueError('인증정보가 있는 자료 참조는 보관할 수 없습니다.')
    return value


class Unit(StrictInput):
    id: ID
    type_label: TypeLabel
    geometry: dict
    exclusive_area_m2: Area | None = None
    core_id: ID | None = None
    entrance: XY | None = None
    access_path: list[XY] | None = Field(default=None, min_length=2, max_length=200)
    unknown_reason: str = Field(default='전용면적·코어 연결 원자료 확인 필요', min_length=1, max_length=300)


class Core(StrictInput):
    id: ID
    geometry: dict
    stairs: dict | None = None
    elevators: list[dict] = Field(default_factory=list, max_length=20)
    entrance: XY | None = None
    basement_anchor: XY | None = None
    basement_level_m: Number | None = None
    unknown_reason: str = Field(default='계단·승강기·출입구 또는 지하 연결 자료 미정', min_length=1, max_length=300)


class Part(StrictInput):
    id: ID
    kind: Literal['COMMON', 'SERVICE', 'WALL']
    geometry: dict


class Facade(StrictInput):
    id: ID
    kind: Literal['PRIMARY_DAYLIGHT', 'OTHER_WINDOW', 'OPAQUE']
    points: tuple[XY, XY]
    unit_id: ID | None = None
    outward_normal: XY | None = None


class Schedule(StrictInput):
    exclusive_m2: Area | None = None
    shared_m2: Area | None = None
    service_m2: Area | None = None
    outline_m2: Area | None = None
    reference: str | None = Field(default=None, min_length=1, max_length=300)
    unknown_reason: str = Field(default='면적표 항목·산정 경계 미확인', min_length=1, max_length=300)

    @field_validator('reference')
    @classmethod
    def safe_reference(cls, value):
        return reference_without_credentials(value)


class Plan(StrictInput):
    id: ID
    name: str = Field(min_length=1, max_length=100)
    outline: dict
    units: list[Unit] = Field(default_factory=list, max_length=200)
    cores: list[Core] = Field(default_factory=list, max_length=50)
    parts: list[Part] = Field(default_factory=list, max_length=200)
    facades: list[Facade] = Field(default_factory=list, max_length=1000)
    building_entrances: list[XY] = Field(default_factory=list, max_length=50)
    area_schedule: Schedule


class Floor(StrictInput):
    floor_no: int = Field(ge=1, le=200, strict=True)
    kind: Literal['RESIDENTIAL', 'PILOTIS', 'ROOF', 'OTHER']
    plan_id: ID | None = None
    elevation_m: Number | None = None
    height_m: float | None = Field(default=None, gt=0, le=20, allow_inf_nan=False)
    unknown_reason: str = Field(default='층별 도면·기준고·층고 미정', min_length=1, max_length=300)


class DrawingReview(StrictInput):
    status: Literal['NOT_REVIEWED', 'OWNER_REVIEWED'] = 'NOT_REVIEWED'
    reviewer: str | None = Field(default=None, min_length=1, max_length=100)
    reviewed_on: date | None = None
    original_sha256: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$')
    note: str = Field(default='원도면과 입력 형상·면적표 대조 전', min_length=1, max_length=500)


class TemplateInput(StrictInput):
    expected_revision: int = Field(ge=1, strict=True)
    template_key: ID
    name: str = Field(min_length=1, max_length=120)
    data_class: Literal['REAL', 'SYNTHETIC_TEST']
    unit: Literal['m']
    axis_order: Literal['xy']
    reference_point: XY = (0, 0)
    north_direction: XY | None = None
    elevation_datum: str | None = Field(default=None, min_length=1, max_length=300)
    allowed_rotations_deg: list[float] = Field(default_factory=lambda: [0], min_length=1, max_length=36)
    source: SourceRecord
    drawing_review: DrawingReview = Field(default_factory=DrawingReview)
    plans: list[Plan] = Field(min_length=1, max_length=30)
    floors: list[Floor] = Field(min_length=1, max_length=200)
    structure_notes: str | None = Field(default=None, min_length=1, max_length=500)
    change_reason: str = Field(min_length=1, max_length=500)

    @field_validator('source')
    @classmethod
    def safe_source(cls, value):
        reference_without_credentials(value.reference)
        return value

    @field_validator('allowed_rotations_deg', mode='before')
    @classmethod
    def rotations(cls, values):
        if not isinstance(values, list) or any(not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or not 0 <= v < 360 for v in values) or len(set(values)) != len(values):
            raise ValueError('회전 목록을 확인하세요.')
        return values


class LibrarySelection(StrictInput):
    expected_revision: int = Field(ge=1, strict=True)
    version_ids: list[ID] = Field(max_length=50)


class MixCheck(StrictInput):
    selections: list[dict] = Field(default_factory=list, max_length=100)
    policy: Literal['EXACT_3_7', 'EXACT', 'UNCONSTRAINED', 'NEAREST_INTEGER', 'EXPLICIT_TOLERANCE'] | None = None
    tolerance_percentage_points: Decimal | None = Field(default=None, ge=0, le=100, allow_inf_nan=False, max_digits=7, decimal_places=4)
    targets: dict[TypeLabel, Decimal] | None = Field(default=None, max_length=50)
    require_targets: bool = False

    @field_validator('targets')
    @classmethod
    def valid_targets(cls, values):
        if values is not None and (not values or any(not v.is_finite() or v < 0 or v > 100 for v in values.values()) or sum(values.values()) != 100):
            raise ValueError('세대수 구성 목표는 합계 100%인 유한한 비율로 지정하세요.')
        return values


class PlanningConditions(StrictInput):
    maximum_exclusive_area_m2: Area | None = None
    allowed_type_labels: list[TypeLabel] | None = Field(default=None, min_length=1, max_length=50)
    mix_targets: dict[TypeLabel, Decimal] | None = Field(default=None, max_length=50)
    mix_policy: Literal['UNCONSTRAINED', 'EXACT', 'NEAREST_INTEGER', 'EXPLICIT_TOLERANCE'] | None = None
    mix_tolerance_percentage_points: Decimal | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    maximum_storeys: int | None = Field(default=None, ge=1, le=200, strict=True)
    coverage_limit_percent: float | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    far_limit_percent: float | None = Field(default=None, ge=0, le=10000, allow_inf_nan=False)

    @field_validator('maximum_storeys', mode='before')
    @classmethod
    def integral_storeys(cls, value):
        if isinstance(value, float) and math.isfinite(value) and value.is_integer():
            return int(value)
        return value

    @field_validator('mix_targets')
    @classmethod
    def valid_targets(cls, values):
        return MixCheck.valid_targets(values)

    @field_validator('allowed_type_labels')
    @classmethod
    def distinct_labels(cls, values):
        if values is not None and len(values) != len(set(values)):
            raise ValueError('허용 주택형이 중복됐습니다.')
        return values


def planning_conditions(project):
    """Only an explicit brief changes legacy goals; it does not approve any law."""
    brief = project.get('planning_brief')
    if brief is None:
        return None
    if not isinstance(brief, dict) or not brief.get('id') or not brief.get('sha256') or not isinstance(brief.get('effective'), dict):
        fail('PLANNING_BRIEF_INVALID', '계획조건의 ID·해시·유효 조건을 확인하세요.')
    try:
        return PlanningConditions.model_validate(brief['effective'])
    except ValueError as exc:
        fail('PLANNING_BRIEF_INVALID', '계획조건의 면적·주택형·구성비를 확인하세요: '+str(exc))


def unit_counts(units):
    labels = sorted({'59', '84'} | {u.type_label if isinstance(u, Unit) else u['type_label'] for u in units})
    return {label: sum((u.type_label if isinstance(u, Unit) else u['type_label']) == label for u in units) for label in labels}


def mix_deviation(counts, targets):
    total = sum(counts.values())
    return sum(abs(Decimal(counts.get(k, 0))-Decimal(total)*Decimal(str(targets.get(k, 0)))/100)
               for k in set(counts) | set(targets))


def mix_counts_match(counts, targets, policy, tolerance=None):
    total = sum(counts.values())
    if not total or policy is None:
        return False
    if policy == 'UNCONSTRAINED':
        return True
    if not targets:
        return False
    differences = [abs(Decimal(counts.get(k, 0))-Decimal(total)*Decimal(str(targets.get(k, 0)))/100)
                   for k in set(counts) | set(targets)]
    if policy in {'EXACT', 'EXACT_3_7'}:
        return all(v == 0 for v in differences)
    if policy == 'NEAREST_INTEGER':
        return all(v <= Decimal('.5') for v in differences)
    return tolerance is not None and all(v*100/total <= tolerance for v in differences)


def fail(code, text):
    raise GeometryError(code, text)


def unique(values, label):
    if len(values) != len(set(values)):
        fail('DUPLICATE_LIBRARY_ID', label+' ID 또는 층 번호가 중복됐습니다.')


def near(a, b):
    return abs(a-b) <= POLICY['area_abs_m2'] + POLICY['area_relative']*max(abs(a), abs(b))


def evaluate_template(data: TemplateInput, project, *, composition_only=False):
    if data.data_class != project['data_class'] or data.source.data_class != data.data_class:
        fail('LIBRARY_DATA_CLASS', '실제 자료와 합성 시험 자료를 같은 프로젝트에 혼합할 수 없습니다.')
    labels = ' '.join(filter(None, [data.name, data.source.title, data.source.provider, data.source.reference,
                                    data.drawing_review.reviewer, data.drawing_review.note])).upper()
    if data.data_class == 'REAL' and ('SYNTHETIC_TEST' in labels or '합성 시험' in labels):
        fail('LIBRARY_SYNTHETIC_RELABEL', '합성 시험으로 표시된 예제는 구분값을 바꾸어 실제 자료로 등록할 수 없습니다.')
    if data.source.retention != 'USER_OWNED':
        fail('LIBRARY_RETENTION', '주동 등록에는 직접 작성·소유한 자료와 보관 근거가 필요합니다.')
    if any(v in (data.source.provider+' '+data.source.reference).lower() for v in ['vworld', 'api.vworld', 'eum.go.kr']):
        fail('LIBRARY_PROVIDER', '외부 조회 자료를 소유 자료로 바꾸어 주동에 등록할 수 없습니다.')
    unique([p.id for p in data.plans], '평면')
    unique([f.floor_no for f in data.floors], '층')
    if sorted(f.floor_no for f in data.floors) != list(range(1, max(f.floor_no for f in data.floors)+1)):
        fail('FLOOR_GAP', '1층부터 전체 층을 빠짐없이 명시하세요. 누락 층을 기준층으로 채우지 않습니다.')
    budget, missing, plans = [0], [], {}
    if data.source.as_of is None:
        missing.append('원자료 기준일 미정 · '+data.source.as_of_unknown_reason)
    if data.source.source_accuracy_m is None:
        missing.append('원자료 좌표 정확도 미정 · '+data.source.accuracy_unknown_reason)
    if data.north_direction is None:
        missing.append('로컬 좌표의 북향 기준 미정')
    elif abs(math.hypot(*data.north_direction)-1) > 1e-6:
        fail('NORTH_DIRECTION', '북향은 로컬 좌표의 단위벡터로 지정하세요.')
    if data.elevation_datum is None:
        missing.append('층별 기준고의 기준면·로컬 원점 정의 미정')
    def poly(value):
        geom, pts = _geometry(value, budget)
        if any(abs(v) > 10000 for p in pts for v in p):
            fail('LOCAL_COORDINATE_RANGE', '주동 좌표는 명시한 기준점의 로컬 미터 좌표로 준비하세요.')
        return geom
    for plan in data.plans:
        prefix = plan.id+': '
        outline = poly(plan.outline)
        unique([x.id for x in [*plan.units, *plan.cores, *plan.parts, *plan.facades]], '평면 구성요소')
        units = {u.id: poly(u.geometry) for u in plan.units}
        cores = {c.id: poly(c.geometry) for c in plan.cores}
        parts = {p.id: poly(p.geometry) for p in plan.parts}
        elements = {**units, **cores, **parts}
        for geom in elements.values():
            if not outline.covers(geom):
                fail('PLAN_OUTSIDE', prefix+'세대·코어·공용부가 외곽 밖에 있습니다.')
        total_area = sum(g.area for g in elements.values())
        union = unary_union(list(elements.values()))
        if total_area-union.area > 1e-6:
            fail('PLAN_OVERLAP', prefix+'세대·코어·공용부·서비스·벽 영역이 면적으로 겹칩니다.')
        residual = outline.difference(union).area
        if not near(residual, 0):
            missing.append(prefix+'미분류 외곽 내부 면적 '+str(round(residual, 4))+'㎡')
        common = unary_union([cores[c.id] for c in plan.cores]+[parts[p.id] for p in plan.parts if p.kind == 'COMMON'])
        vertical_components = []
        for core in plan.cores:
            sub = []
            if core.stairs is None:
                missing.append(prefix+core.id+' 계단 미정 · '+core.unknown_reason)
            else:
                sub.append(poly(core.stairs))
            if not core.elevators:
                missing.append(prefix+core.id+' 승강기 자료 미정 · '+core.unknown_reason)
            sub.extend(poly(v) for v in core.elevators)
            if any(not cores[core.id].covers(g) for g in sub) or sum(g.area for g in sub)-unary_union(sub).area > 1e-6:
                fail('CORE_COMPONENT', prefix+'계단·승강기의 코어 포함 또는 겹침을 확인하세요.')
            vertical_components.extend(sub)
            for label, point in [('코어 출입구', core.entrance), ('지하 연결 기준점', core.basement_anchor)]:
                if point is None:
                    missing.append(prefix+core.id+' '+label+' 미정 · '+core.unknown_reason)
                elif not cores[core.id].covers(Point(point)):
                    fail('CORE_POINT', prefix+label+'가 코어 밖에 있습니다.')
            if core.entrance and cores[core.id].boundary.distance(Point(core.entrance)) > .001:
                fail('CORE_ENTRANCE', prefix+'코어 출입구는 코어 경계에 표시하세요.')
        access_space = common.difference(unary_union(vertical_components))
        for unit in plan.units:
            geom = units[unit.id]
            if unit.exclusive_area_m2 is None:
                missing.append(prefix+unit.id+' 전용면적 미정 · '+unit.unknown_reason)
            elif not near(geom.area, unit.exclusive_area_m2):
                fail('UNIT_AREA_MISMATCH', prefix+unit.id+' 전용 경계 도형과 실제 전용면적이 다릅니다.')
            if unit.core_id is None:
                missing.append(prefix+unit.id+' 코어 연결 미정 · '+unit.unknown_reason)
            elif unit.core_id not in cores:
                fail('CORE_REFERENCE', prefix+'세대가 참조한 코어가 없습니다.')
            if unit.entrance is None or unit.access_path is None:
                missing.append(prefix+unit.id+' 출입구·코어 접근 경로 미정 · '+unit.unknown_reason)
            else:
                door = Point(unit.entrance)
                path = LineString(unit.access_path)
                if geom.boundary.distance(door) > .001 or path.length <= 0 or Point(unit.access_path[0]).distance(door) > .001:
                    fail('UNIT_ENTRANCE', prefix+'세대 출입구와 접근 경로 시작점을 확인하세요.')
                if not access_space.buffer(.001).covers(path):
                    fail('CORE_ACCESS', prefix+'접근 경로가 공용부·코어를 벗어나거나 세대·벽을 가로지릅니다.')
                target = next((c for c in plan.cores if c.id == unit.core_id), None)
                if target and target.entrance and Point(unit.access_path[-1]).distance(Point(target.entrance)) > .001:
                    fail('CORE_ACCESS', prefix+'접근 경로 끝이 지정 코어 출입구와 다릅니다.')
        facade_lines, daylight_units = [], set()
        for face in plan.facades:
            line = LineString(face.points)
            if line.length <= 0 or not outline.boundary.buffer(.001).covers(line):
                fail('FACADE_BOUNDARY', prefix+'입면 선분은 외곽·중정 경계에 표시하세요.')
            facade_lines.append(line)
            if face.kind != 'OPAQUE':
                if face.unit_id not in units or not units[face.unit_id].boundary.buffer(.001).covers(line):
                    fail('WINDOW_REFERENCE', prefix+'창의 세대와 세대 경계를 확인하세요.')
                if face.outward_normal is None:
                    missing.append(prefix+face.id+' 창의 외향 방향 미정')
                else:
                    nx, ny = face.outward_normal
                    dx, dy = face.points[1][0]-face.points[0][0], face.points[1][1]-face.points[0][1]
                    if abs(math.hypot(nx, ny)-1) > 1e-6 or abs((nx*dx+ny*dy)/line.length) > 1e-6:
                        fail('WINDOW_NORMAL', prefix+'창 외향 방향은 선분에 수직인 단위벡터여야 합니다.')
                    mid = line.interpolate(.5, normalized=True)
                    if units[face.unit_id].covers(Point(mid.x+nx*.01, mid.y+ny*.01)):
                        fail('WINDOW_NORMAL', prefix+'창 방향이 세대 안쪽입니다.')
                if face.kind == 'PRIMARY_DAYLIGHT':
                    daylight_units.add(face.unit_id)
        facade_union = unary_union(facade_lines)
        if sum(g.length for g in facade_lines)-facade_union.length > 1e-6:
            fail('FACADE_OVERLAP', prefix+'외곽 선분이 길이로 중복되거나 창·벽 분류가 상충합니다.')
        if outline.boundary.difference(facade_union.buffer(.001)).length > .01:
            missing.append(prefix+'외곽의 창·벽면 분류 미완료')
        for unit in plan.units:
            if unit.id not in daylight_units:
                missing.append(prefix+unit.id+' 주채광 창·면 미정')
        if not plan.building_entrances:
            missing.append(prefix+'주동 출입구 미정')
        for point in plan.building_entrances:
            if outline.boundary.distance(Point(point)) > .001 or not common.buffer(.001).covers(Point(point)):
                fail('BUILDING_ENTRANCE', prefix+'주동 출입구와 공용 접근 영역을 확인하세요.')
        measured = {'exclusive_m2': sum(g.area for g in units.values()), 'shared_m2': common.area,
                    'service_m2': sum(parts[p.id].area for p in plan.parts if p.kind == 'SERVICE'), 'outline_m2': outline.area}
        for field, value in measured.items():
            declared = getattr(plan.area_schedule, field)
            if declared is None:
                missing.append(prefix+field+' 면적표 미정 · '+plan.area_schedule.unknown_reason)
            elif not near(value, declared):
                fail('SCHEDULE_MISMATCH', prefix+field+' 면적표와 도형 면적이 다릅니다.')
        if plan.area_schedule.reference is None:
            missing.append(prefix+'면적표 산정 근거 미정')
        plans[plan.id] = {'id': plan.id, 'name': plan.name, 'areas': measured, 'unassigned_m2': residual,
                          'declared_exclusive_m2': sum(u.exclusive_area_m2 for u in plan.units) if all(u.exclusive_area_m2 is not None for u in plan.units) else None,
                          'unit_counts': unit_counts(plan.units),
                          'display': {'outline': mapping(outline), 'features': [
                              {'id': x.id, 'kind': 'UNIT_'+x.type_label if isinstance(x, Unit) else 'CORE' if isinstance(x, Core) else x.kind,
                               'geometry': mapping(elements[x.id])} for x in [*plan.units, *plan.cores, *plan.parts]]}}
    counts = {'59': 0, '84': 0}; known_outline = known_exclusive = declared_exclusive = 0; floors = []; complete = True
    sorted_floors = sorted(data.floors, key=lambda x: x.floor_no)
    last_top = None
    for floor in sorted_floors:
        if floor.plan_id is not None and floor.plan_id not in plans:
            fail('FLOOR_PLAN_REFERENCE', '층에서 참조한 평면이 없습니다.')
        plan = plans.get(floor.plan_id)
        if plan is None:
            missing.append(str(floor.floor_no)+'층 평면 미정 · '+floor.unknown_reason); complete = False
        if floor.elevation_m is None or floor.height_m is None:
            missing.append(str(floor.floor_no)+'층 기준고·층고 미정 · '+floor.unknown_reason)
        elif last_top is not None and abs(floor.elevation_m-last_top) > .001:
            fail('FLOOR_LEVEL', '층간 기준고와 아래층 층고가 이어지지 않습니다.')
        last_top = floor.elevation_m+floor.height_m if floor.elevation_m is not None and floor.height_m is not None else None
        c = plan['unit_counts'] if plan else None
        if plan:
            if floor.kind in {'PILOTIS', 'ROOF'} and sum(c.values()):
                fail('FLOOR_KIND', '필로티·옥탑으로 분류한 층에 주거세대가 있습니다. 층별 용도를 확인하세요.')
            if floor.kind == 'RESIDENTIAL' and not sum(c.values()):
                fail('FLOOR_KIND', '주거층에 세대가 없습니다.')
            for kind, number in c.items():
                counts[kind] = counts.get(kind, 0) + number
            known_outline += plan['areas']['outline_m2']; known_exclusive += plan['areas']['exclusive_m2']
            if declared_exclusive is not None:
                declared_exclusive = declared_exclusive+plan['declared_exclusive_m2'] if plan['declared_exclusive_m2'] is not None else None
        floors.append({'floor_no': floor.floor_no, 'kind': floor.kind, 'plan_id': floor.plan_id, 'unit_counts': c,
                       'elevation_m': floor.elevation_m, 'height_m': floor.height_m})
    review = data.drawing_review
    if complete and sum(counts.values()) == 0:
        missing.append('주거세대가 있는 주동 구성 미등록')
    if not composition_only and (review.status != 'OWNER_REVIEWED' or not review.reviewer or not review.reviewed_on or not review.original_sha256 or (data.data_class == 'REAL' and review.original_sha256 in {'0'*64, 'f'*64})):
        missing.append('원도면 해시·검토자·검토일을 갖춘 소유자 대조 검토 전')
    if review.reviewed_on and review.reviewed_on > datetime.now(timezone(timedelta(hours=9))).date():
        fail('FUTURE_REVIEW', '검토일은 미래일 수 없습니다.')
    missing = list(dict.fromkeys(missing))
    ready = not missing
    return {'policy': POLICY, 'template_key': data.template_key, 'name': data.name, 'data_class': data.data_class,
            'status': ('SYSTEM_COMPOSITION_GEOMETRY' if composition_only else 'OWNER_REVIEWED_GEOMETRY') if ready else 'INCOMPLETE', 'can_use_for_geometry_generation': ready,
            'can_generate_suitable_actual_candidate': False, 'regulatory_status': 'UNKNOWN', 'actual_site_verified': False,
            'source_review_status': 'SYSTEM_COMPOSITION_NOT_OWNER_REVIEWED' if composition_only else 'USER_ATTESTATION_NOT_INDEPENDENT_CERTIFICATION',
            'input': data.model_dump(mode='json', exclude={'expected_revision'}), 'plans': list(plans.values()),
            'floor_ledger': floors, 'totals': {'unit_counts': counts if complete else None, 'unit_count': sum(counts.values()) if complete else None,
                'known_unit_counts': counts, 'known_outline_area_m2': known_outline, 'known_exclusive_area_m2': known_exclusive,
                'declared_exclusive_area_m2': declared_exclusive if complete else None,
                'regulatory_gfa_m2': None, 'far_pct': None}, 'missing': missing,
            'basement_connection_status': 'NOT_EVALUATED', 'structural_safety_status': 'NOT_EVALUATED',
            'unknown_reasons': {'regulatory_gfa_m2': 'P05 법규별 면적 산정 절차 검증 전',
                               'far_pct': '적용 대지면적·법정 규칙 미확정', 'basement_connection': '지하 레벨·주차 계획과의 실제 연결은 P08 이후 검토',
                               'structural_safety': '기하 검토로 구조 안전을 판정하지 않음'},
            'project_scope_sha256': canonical_hash(project['business_scope'])}


def mix_result(versions, data: MixCheck):
    counts = {'59': 0, '84': 0}
    unknown = []
    incomplete = False
    seen, seen_keys = set(), set()
    for item in data.selections:
        if set(item) != {'version_id', 'count'} or not isinstance(item['count'], int) or isinstance(item['count'], bool) or not 1 <= item['count'] <= 1000:
            fail('MIX_SELECTION', '각 선택에는 버전 ID와 1~1000의 정수 동 수를 명시하세요.')
        if not isinstance(item['version_id'], str) or item['version_id'] in seen:
            fail('MIX_SELECTION', '주동 버전 ID를 중복 없이 지정하세요.')
        seen.add(item['version_id'])
        row = next((v for v in versions if v['id'] == item['version_id']), None)
        if row is None:
            fail('MIX_VERSION', '이 프로젝트에 저장한 주동 버전만 비교할 수 있습니다.')
        if row['template_key'] in seen_keys:
            fail('MIX_VERSION', '같은 주동 키의 여러 버전을 동시에 집계할 수 없습니다.')
        seen_keys.add(row['template_key'])
        if not row['can_use_for_geometry_generation'] or row['totals']['unit_counts'] is None:
            unknown.append(row['name']+' 미완성 템플릿')
            incomplete = True
        else:
            for k, number in row['totals']['unit_counts'].items():
                counts[k] = counts.get(k, 0) + number*item['count']
    total = sum(counts.values())
    if not data.selections or not total:
        unknown.append('집계할 세대 없음')
    if data.policy is None:
        unknown.append('정수 구성비 정책 미선택')
    if (data.policy == 'EXACT' or data.require_targets and data.policy != 'UNCONSTRAINED') and data.targets is None:
        unknown.append('세대수 구성 목표 미정')
    if data.policy == 'EXPLICIT_TOLERANCE' and data.tolerance_percentage_points is None:
        fail('MIX_TOLERANCE', '허용오차 비교에는 사용자가 지정한 %p가 필요합니다.')
    if data.policy != 'EXPLICIT_TOLERANCE' and data.tolerance_percentage_points is not None:
        fail('MIX_TOLERANCE', '허용오차는 해당 비교 정책에서만 입력하세요.')
    actual = Decimal(counts['59'])*100/total if total else None
    targets = data.targets if data.targets is not None else {} if data.require_targets else {'59': Decimal(30), '84': Decimal(70)}
    if data.policy == 'EXACT_3_7':
        targets = {'59': Decimal(30), '84': Decimal(70)}
    actual_percentages = {k: Decimal(counts.get(k, 0))*100/total for k in sorted(set(counts)|set(targets))} if total else {}
    adaptive = data.require_targets or data.targets is not None or data.policy in {'UNCONSTRAINED','EXACT'} or bool(set(counts)-{'59','84'})
    deviation = max((abs(v-Decimal(str(targets.get(k, 0)))) for k, v in actual_percentages.items()), default=None) if adaptive else abs(actual-Decimal(30)) if actual is not None else None
    passed = None
    if not unknown:
        if data.policy == 'UNCONSTRAINED':
            passed = True
        elif data.policy in {'EXACT_3_7', 'EXACT'}:
            passed = all(Decimal(counts.get(k, 0))*100 == Decimal(total)*Decimal(str(targets.get(k, 0))) for k in set(counts)|set(targets))
        elif data.policy == 'NEAREST_INTEGER':
            passed = all(abs(Decimal(counts.get(k, 0))-Decimal(total)*Decimal(str(targets.get(k, 0)))/100) <= Decimal('.5') for k in set(counts)|set(targets))
        else:
            passed = deviation <= data.tolerance_percentage_points
    result = {'status': 'UNKNOWN' if unknown else 'MATCH' if passed else 'MISMATCH', 'policy': data.policy,
            'policy_is_project_approved': False, 'target': {} if data.policy == 'UNCONSTRAINED' else {k: float(v) for k,v in targets.items()} if adaptive else {'59':30,'84':70}, 'unit_counts': None if incomplete else counts,
            'known_subtotal_counts': counts, 'total_units': None if incomplete else total,
            'actual_59_pct': str(actual) if actual is not None and not incomplete else None,
            'deviation_percentage_points': str(deviation) if deviation is not None and not incomplete else None, 'unknown_reasons': unknown,
            'legal_status': 'UNKNOWN', 'note': '정책 비교 실험이며 실제 프로젝트의 정책 승인·적합 판정이 아님'}
    if adaptive:
        result.update(actual_percentages={k: str(v) for k,v in actual_percentages.items()} if not incomplete else None,
                      deviation_units=str(mix_deviation(counts, targets)) if targets and data.policy != 'UNCONSTRAINED' and not incomplete else '0' if data.policy == 'UNCONSTRAINED' else None)
    return result
