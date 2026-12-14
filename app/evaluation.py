"""P05 independent evaluator. Test rules are never verified statutory rules.

No candidate-supplied score, geometry, floor counts or template totals are trusted.
All placements are rigid transforms of revalidated immutable library inputs.
"""
import math
from datetime import date
from decimal import Decimal
from fractions import Fraction
from typing import Literal

from pydantic import Field, field_validator
from shapely import affinity
from shapely.geometry import Point, LineString, mapping
from shapely.ops import unary_union

from .models import StrictInput, SourceRecord
from .geometry import _geometry, canonical_hash, fingerprint, GeometryError
from .building_library import (ID, Number, XY, MixCheck, TemplateInput, evaluate_template,
                               mix_result, unit_counts, planning_conditions, reference_without_credentials, POLICY as LIBRARY_POLICY)

POLICY = {'version':'evaluation-1', 'unit':'m', 'axis_order':'xy', 'rotation':'CCW about template reference point',
          'touching_buildings':'collision', 'distance_numeric_m':1e-7,
          'meaning':'수치 비교 오차이며 원자료 정확도·법규 허용오차 아님',
          'max_placements':50, 'max_floor_instances':2000, 'max_transformed_vertices':250000}
KINDS = ['USE_ELIGIBILITY','BOUNDARY_SETBACK','ROAD_SETBACK','BUILDING_LINE','BUILDING_SEPARATION',
         'HEIGHT','STOREYS','COVERAGE','FAR','SUNLIGHT','FACILITIES','PARKING_DEMAND','FIRE_EGRESS_ACCESS']
COMPONENTS = Literal['UNIT','CORE','COMMON','SERVICE','WALL']
D = Decimal


def fail(code, text, status=422):
    raise GeometryError(code, text, status)


class Placement(StrictInput):
    id: ID
    template_version_id: ID
    x_m: float = Field(strict=True, ge=-10000000, le=10000000, allow_inf_nan=False)
    y_m: float = Field(strict=True, ge=-10000000, le=10000000, allow_inf_nan=False)
    rotation_deg: float = Field(default=0, ge=0, lt=360, allow_inf_nan=False)
    base_elevation_m: Number = 0


class Evidence(StrictInput):
    reference: str = Field(min_length=1, max_length=500)
    reference_date: date
    scope: str = Field(min_length=1, max_length=300)
    procedure: str = Field(min_length=1, max_length=300)

    @field_validator('reference')
    @classmethod
    def safe_reference(cls, value): return reference_without_credentials(value)


class TestRule(StrictInput):
    kind: Literal['USE_ELIGIBILITY','BOUNDARY_SETBACK','ROAD_SETBACK','BUILDING_LINE','BUILDING_SEPARATION',
                  'HEIGHT','STOREYS','COVERAGE','FAR','SUNLIGHT','FACILITIES','PARKING_DEMAND','FIRE_EGRESS_ACCESS']
    applicability: Literal['APPLIES','NOT_APPLICABLE','UNKNOWN'] = 'UNKNOWN'
    value: float | None = Field(default=None, ge=0, le=1000000, allow_inf_nan=False)
    allowed: bool | None = Field(default=None, strict=True)
    evidence: Evidence | None = None
    reason: str = Field(min_length=1, max_length=500)


class AreaPolicy(StrictInput):
    coverage_components: list[COMPONENTS] = Field(min_length=1, max_length=5)
    far_components_by_floor_kind: dict[str,list[COMPONENTS]]

    @field_validator('far_components_by_floor_kind')
    @classmethod
    def floor_kinds(cls, value):
        if set(value)!={'RESIDENTIAL','PILOTIS','ROOF','OTHER'}:
            raise ValueError('모든 층 용도의 포함 목록을 명시하세요.')
        if any(len(v)!=len(set(v)) for v in value.values()): raise ValueError('중복 면적 항목')
        return value

    @field_validator('coverage_components')
    @classmethod
    def distinct(cls, value):
        if len(value)!=len(set(value)): raise ValueError('중복 면적 항목')
        return value


class ParkingBand(StrictInput):
    min_exclusive_m2: Decimal = Field(ge=0, le=1000000, allow_inf_nan=False, max_digits=18, decimal_places=8)
    max_exclusive_m2: Decimal | None = Field(default=None, gt=0, le=1000000, allow_inf_nan=False, max_digits=18, decimal_places=8)
    per_dwelling_minimum: Decimal = Field(ge=0, le=100, allow_inf_nan=False, max_digits=18, decimal_places=8)
    area_divisor_m2: Decimal | None = Field(default=None, gt=0, le=1000000, allow_inf_nan=False, max_digits=18, decimal_places=8)


class NonResidentialRate(StrictInput):
    use_code: ID
    area_divisor_m2: Decimal = Field(gt=0, le=1000000, allow_inf_nan=False, max_digits=18, decimal_places=8)


class ParkingQuota(StrictInput):
    kind: ID
    fraction: Decimal = Field(ge=0, le=1, allow_inf_nan=False, max_digits=18, decimal_places=8)
    included_in_total: Literal[True] = True


class ParkingPolicy(StrictInput):
    residential_bands: list[ParkingBand] = Field(min_length=1, max_length=20)
    non_residential_rates: list[NonResidentialRate] = Field(default_factory=list, max_length=20)
    rounding_scope: Literal['PER_DWELLING','PER_BUILDING','PROJECT']
    quotas: list[ParkingQuota] = Field(default_factory=list, max_length=20)


class OtherUse(StrictInput):
    id: ID
    use_code: ID
    building_id: ID
    parking_basis_area_m2: Decimal = Field(gt=0, le=1000000, allow_inf_nan=False, max_digits=18, decimal_places=8)
    reason: str = Field(min_length=1, max_length=300)


class Facility(StrictInput):
    id: ID
    kind: ID
    geometry: dict


class FacilityNeed(StrictInput):
    kind: ID
    min_dwelling_trigger: int = Field(ge=0, le=100000, strict=True)
    base_area_m2: float = Field(ge=0, le=1000000, allow_inf_nan=False)
    per_dwelling_area_m2: float = Field(ge=0, le=10000, allow_inf_nan=False)


class SunSample(StrictInput):
    direction_to_sun: tuple[Number,Number,Number]
    represented_minutes: int = Field(gt=0, le=1440, strict=True)

    @field_validator('direction_to_sun')
    @classmethod
    def direction(cls, v):
        if abs(math.sqrt(sum(x*x for x in v))-1)>1e-6 or v[2]<=0: raise ValueError('상향 태양 단위벡터')
        return v


class SunProbe(StrictInput):
    id: ID
    point: tuple[Number,Number,Number]


class TestContext(StrictInput):
    data_class: Literal['SYNTHETIC_TEST']
    coordinate_system: Literal['LOCAL_METRE']
    source: SourceRecord
    site_geometry: dict | None = None
    regulatory_site_area_m2: float | None = Field(default=None, gt=0, le=100000000, allow_inf_nan=False)
    roads: list[dict] | None = Field(default=None, max_length=30)
    buildable_geometry: dict | None = None
    rules: list[TestRule] = Field(default_factory=list, max_length=13)
    area_policy: AreaPolicy | None = None
    parking_policy: ParkingPolicy | None = None
    mix_policy: Literal['EXACT_3_7','NEAREST_INTEGER','EXPLICIT_TOLERANCE'] | None = None
    mix_tolerance_percentage_points: Decimal | None = Field(default=None, ge=0, le=100, allow_inf_nan=False, max_digits=7, decimal_places=4)
    facilities: list[Facility] | None = Field(default=None, max_length=30)
    facility_needs: list[FacilityNeed] = Field(default_factory=list, max_length=30)
    other_uses: list[OtherUse] = Field(default_factory=list, max_length=50)
    sun_samples: list[SunSample] = Field(default_factory=list, max_length=24)
    sun_probes: list[SunProbe] = Field(default_factory=list, max_length=30)


class EvaluationInput(StrictInput):
    floor_profiles:list[dict]=Field(default_factory=list,max_length=12,exclude_if=lambda v:not v)
    expected_revision: int = Field(ge=1, strict=True)
    candidate_key: ID
    name: str = Field(min_length=1, max_length=120)
    data_class: Literal['REAL','SYNTHETIC_TEST']
    unit: Literal['m']
    axis_order: Literal['xy']
    placements: list[Placement] = Field(min_length=1, max_length=50)
    test_context: TestContext | None = None
    change_reason: str = Field(min_length=1, max_length=500)


def dependencies(project):
    result = {'site_input_sha256':fingerprint(project),'site_version_id':project['site']['boundary_version_id'],
            'site_is_current':project['site']['boundary_is_current'],
            'rule_draft_id':project['regulations']['draft_id'],'rules_is_current':project['regulations']['is_current'],
            'library_selection_sha256':project['library']['selection_sha256'],
            'integer_policy':project['library']['integer_policy'],
            'business_scope_sha256':canonical_hash(project['business_scope']),'data_class':project['data_class']}
    if project.get('planning_brief') is not None:
        planning_conditions(project)
        result['planning_brief'] = {k:project['planning_brief'][k] for k in ['id','sha256']}
    if project.get('trial_separation_policy'):
        result['trial_separation_policy_sha256']=project['trial_separation_policy']['sha256']
    if project.get('real_rule_binding'):
        result['real_rule_binding']=project['real_rule_binding']
        result['real_rules_current']=bool(project.get('real_rules'))
    if project['data_class']=='REAL':
        from .design_orientation import POLICY as orientation_policy
        from .site_distance import VERSION as distance_version
        from .height_measurement import VERSION as height_version
        from .floor_profiles import VERSION as profile_version
        from .height_profiles import VERSION as composition_version
        result['floor_profile_version']=profile_version
        result['floor_composition_version']=composition_version
        result['height_measurement_version']=height_version
        result['site_distance_engine_version']=distance_version
        result['orientation_policy_sha256']=canonical_hash(orientation_policy)
        result['real_drawing_contract']='source-floor-drawing-1'
        result['legal_reference_date']=project.get('regulations',{}).get('context',{}).get('reference_date')
    return result


def parking_demand(policy, dwellings, other_uses, building_ids):
    """Exact rational tree from decimal inputs; no rounded intermediate quotients."""
    bands=sorted(policy.residential_bands,key=lambda b:b.min_exclusive_m2)
    for i,b in enumerate(bands):
        if b.max_exclusive_m2 is not None and b.max_exclusive_m2<=b.min_exclusive_m2:
            fail('PARKING_BAND','주차 면적 구간의 하한·상한을 확인하세요.')
        if i and (bands[i-1].max_exclusive_m2 is None or bands[i-1].max_exclusive_m2>b.min_exclusive_m2):
            fail('PARKING_BAND','주차 면적 구간이 중복됩니다.')
    rates={r.use_code:r.area_divisor_m2 for r in policy.non_residential_rates}
    if len(rates)!=len(policy.non_residential_rates) or len({q.kind for q in policy.quotas})!=len(policy.quotas):
        fail('PARKING_DUPLICATE','주차 용도·종류별 기준이 중복됐습니다.')
    rows=[];missing=[]
    for u in dwellings:
        a=D(str(u['exclusive_area_m2']))
        band=next((b for b in bands if b.min_exclusive_m2<=a and (b.max_exclusive_m2 is None or a<b.max_exclusive_m2)),None)
        if band is None:
            missing.append(u['id']+' 적용 면적 구간 없음');continue
        area_term=Fraction(a)/Fraction(band.area_divisor_m2) if band.area_divisor_m2 is not None else None
        minimum=Fraction(band.per_dwelling_minimum)
        raw=max(minimum,area_term) if area_term is not None else minimum
        rows.append({'id':u['id'],'building_id':u['building_id'],'use':'RESIDENTIAL','exclusive_m2':str(a),
                     'band_min_inclusive':str(band.min_exclusive_m2),'band_max_exclusive':str(band.max_exclusive_m2) if band.max_exclusive_m2 is not None else None,
                     'minimum':str(band.per_dwelling_minimum),'area_term':str(area_term) if area_term is not None else None,'raw':str(raw)})
    for use in other_uses:
        if use.building_id not in building_ids: fail('PARKING_BUILDING','비주거 용도의 동 참조가 없습니다.')
        if use.use_code not in rates:
            missing.append(use.id+' 비주거 용도별 산식 없음');continue
        rows.append({'id':use.id,'building_id':use.building_id,'use':use.use_code,'basis_area_m2':str(use.parking_basis_area_m2),
                     'area_divisor_m2':str(rates[use.use_code]),'raw':str(Fraction(use.parking_basis_area_m2)/Fraction(rates[use.use_code]))})
    groups={}
    for r in rows:
        key=r['id'] if policy.rounding_scope=='PER_DWELLING' else r['building_id'] if policy.rounding_scope=='PER_BUILDING' else 'PROJECT'
        groups[key]=groups.get(key,Fraction(0))+Fraction(r['raw'])
    ceil=lambda v:-(-v.numerator//v.denominator)
    tree=[{'group':k,'raw':str(v),'ceiling':ceil(v)} for k,v in sorted(groups.items())]
    total=None if missing else sum(g['ceiling'] for g in tree)
    return {'status':'UNKNOWN' if missing else 'CALCULATED_TEST_ONLY','total_required':total,
            'rounding_scope':policy.rounding_scope,'rounding':'CEILING','arithmetic':'EXACT_RATIONAL','rows':rows,'groups':tree,
            'quotas':[{'kind':q.kind,'fraction':str(q.fraction),'required':ceil(Fraction(total)*Fraction(q.fraction)) if total is not None else None,
                       'included_in_total':True} for q in policy.quotas],
            'quota_sum_is_total':False,'actual_valid_capacity':None,'shortage':None,'missing':missing,
            'capacity_reason':'P08 유효 구획·접근·차량 궤적 검증 전. 필요대수 산정은 공급 충족이 아님'}


def sampled_shadows(context, prisms):
    """Ray/prism diagnostic at supplied instants. No continuous sunlight certification."""
    result=[]
    for probe in context.sun_probes:
        x,y,z=probe.point; samples=[]
        for sample in context.sun_samples:
            dx,dy,dz=sample.direction_to_sun;blocked=[]
            for bid,g,z0,z1 in prisms:
                lo=max(1e-6,(z0-z)/dz);hi=(z1-z)/dz
                if hi<=lo: continue
                if math.hypot(dx,dy)<1e-10:
                    hit=g.covers(Point(x,y))
                else:
                    line=LineString([(x+dx*lo,y+dy*lo),(x+dx*hi,y+dy*hi)])
                    hit=g.intersects(line)
                if hit: blocked.append(bid)
            samples.append({'direction':sample.direction_to_sun,'represented_minutes':sample.represented_minutes,'occluder_ids':sorted(set(blocked)),'sunlit':not blocked})
        result.append({'probe_id':probe.id,'samples':samples,'sampled_sunlit_minutes':sum(s['represented_minutes'] for s in samples if s['sunlit']),
                       'continuous_sunlight_minutes':None,'legal_compliance':'UNKNOWN'})
    return result


def _transient_trial_project(project, boundary, context=None):
    """Validate the internal memory-only trial contract without relabeling its site.

    Only P04 template verification receives the shallow SYNTHETIC_TEST view. The
    business scope, REAL project and provider boundary remain original inputs.
    This function has no storage side effects and grants no persistence rights.
    """
    if project.get('data_class') != 'REAL' or context is not None:
        fail('TRANSIENT_TRIAL_CLASS', '일시 시험은 실제 대지와 합성 주동만 사용하며 시험 대지·규칙을 섞지 않습니다.')
    if (not boundary or boundary.get('object_type') != 'TransientTrialBoundary'
            or boundary.get('data_class') != 'REAL'
            or boundary.get('retention', {}).get('can_persist') is not False
            or boundary.get('retention', {}).get('mode') != 'TRANSIENT_ONLY'):
        fail('TRANSIENT_TRIAL_RETENTION', '일시 시험 전용 경계와 보관 불가 계약이 필요합니다.')
    site = project['site']
    if (not site.get('boundary_is_current') or boundary.get('id') != site.get('boundary_version_id')
            or boundary.get('project_id') != project['id']
            or boundary.get('input_fingerprint') != fingerprint(project)):
        fail('TRANSIENT_TRIAL_BOUNDARY_STALE', '일시 시험 경계가 현재 프로젝트·선택 필지와 다릅니다.', 409)
    if canonical_hash({k: v for k, v in boundary.items() if k != 'sha256'}) != boundary.get('sha256'):
        fail('TRANSIENT_TRIAL_BOUNDARY_HASH', '일시 시험 경계의 무결성을 확인할 수 없습니다.')
    if (boundary.get('status') not in {'GEOMETRY_REVIEWED', 'CONDITIONAL_GEOMETRY'}
            or boundary.get('scope_status') != 'CONFIRMED'):
        fail('TRANSIENT_TRIAL_BOUNDARY_SCOPE', '현재 선택한 전체 필지 범위를 연결한 일시 경계가 필요합니다.')
    coordinate = boundary.get('calculation', {})
    if (coordinate.get('unit') != 'm' or coordinate.get('axis_order') != 'xy'
            or coordinate.get('crs') not in {'EPSG:5186', 'EPSG:5179'}
            or tuple(coordinate.get('origin', (0, 0))) != (0, 0)
            or coordinate.get('rotation_deg', 0) != 0):
        fail('TRANSIENT_TRIAL_COORDINATES', '일시 경계는 투영 미터·xy 절대좌표여야 합니다.')
    return {**project, 'data_class': 'SYNTHETIC_TEST'}


def evaluate(data: EvaluationInput, project, versions, boundary=None, *, transient_trial=False):
    if data.data_class!=project['data_class']: fail('EVALUATION_CLASS','프로젝트와 평가의 실제·시험 구분이 다릅니다.')
    source_versions=versions
    from .floor_profiles import resolve
    versions,profile_checks=resolve(project,versions,data.floor_profiles)
    if data.floor_profiles and transient_trial:fail('DERIVED_PROFILE','합성 시험에 파생 실주동을 섞지 않습니다.')
    for placement in data.placements:
        prof=next((r for r in data.floor_profiles if r['source_template_version_id']==placement.template_version_id),None)
        if prof and placement.base_elevation_m!=prof['base_elevation_m']:fail('DERIVED_PROFILE_DATUM','배치 기준고가 봉인된 층 구성 기준고와 다릅니다.')
    ctx=data.test_context
    template_project = _transient_trial_project(project, boundary, ctx) if transient_trial else project
    if not transient_trial and boundary and boundary.get('object_type') == 'TransientTrialBoundary':
        fail('TRANSIENT_TRIAL_REQUIRED', '일시 시험 경계는 보관 경로에서 사용할 수 없습니다.')
    conditions=planning_conditions(project)
    if conditions is not None and (project['planning_brief'].get('status') != 'CONDITIONAL' or project['planning_brief'].get('is_current') is False):
        raise GeometryError('PLANNING_BRIEF_STALE', '이전 입력 또는 복원된 계획입니다. 원자료로 새 계획 조건을 만든 뒤 평가하세요.', 409)
    if ctx and project['data_class']!='SYNTHETIC_TEST': fail('TEST_CONTEXT_REAL','합성 대지·시험 기준은 실제 프로젝트에서 사용할 수 없습니다.')
    if not transient_trial and data.data_class=='REAL' and ('SYNTHETIC_TEST' in data.name.upper() or '합성 시험' in data.name):
        fail('EVALUATION_RELABEL','합성 시험으로 표시한 평가를 실제 자료로 저장할 수 없습니다.')
    if ctx and (ctx.source.data_class!='SYNTHETIC_TEST' or ctx.source.retention!='USER_OWNED'):
        fail('TEST_SOURCE','시험 문맥은 직접 작성·소유한 SYNTHETIC_TEST 자료만 보관합니다.')
    if ctx and any(v in (ctx.source.provider+' '+ctx.source.reference).lower() for v in ['vworld','브이월드','eum.go.kr','토지이음']):
        fail('TEST_SOURCE_PROVIDER','알려진 외부 API 자료를 소유 시험 도형으로 재표시해 보관할 수 없습니다.')
    if ctx: reference_without_credentials(ctx.source.reference)
    if ctx and sum(s.represented_minutes for s in ctx.sun_samples)>1440: fail('SUN_SAMPLE_DURATION','하루 표본의 대표 시간 합계는 1440분 이하로 지정하세요.')
    if len({p.id for p in data.placements})!=len(data.placements): fail('PLACEMENT_ID','동 ID가 중복됐습니다.')
    if ctx and len({r.kind for r in ctx.rules})!=len(ctx.rules): fail('RULE_DUPLICATE','같은 종류의 시험 규칙이 중복됐습니다.')
    checks=[];budget=[0];world=[];dwellings=[];floor_rows=[];prisms=[];used={};transformed_vertices=0
    def polygon(raw):
        g=_geometry(raw,budget)[0]
        if not math.isfinite(g.area) or (ctx and any(abs(v)>10000 for v in g.bounds)):
            fail('EVALUATION_COORDINATES','합성 로컬 도형의 좌표 범위·유한 면적을 확인하세요.')
        return g
    def check(key,status,reason,measured=None,limit=None,evidence=None,details=None):
        row={'rule_id':key,'status':status,'reason':reason,'measured':measured,'limit':limit,
             'evidence':evidence,'mandatory':True,'details':details}
        checks.append(row);return row
    selected=set(project['library']['selected_version_ids'])
    for placement in data.placements:
        row=next((v for v in versions if v['id']==placement.template_version_id),None)
        if row is None or row['id'] not in selected: fail('UNPINNED_TEMPLATE','현재 프로젝트에 선택·고정한 주동 버전만 배치하세요.')
        if canonical_hash({k:v for k,v in row.items() if k!='sha256'})!=row['sha256']: fail('TEMPLATE_HASH','주동 버전 무결성을 확인할 수 없습니다.')
        if row['policy']!=LIBRARY_POLICY: fail('TEMPLATE_POLICY','주동 검토 정책이 달라 새 버전의 검토가 필요합니다.')
        if row['data_class']!=template_project['data_class']: fail('TEMPLATE_CLASS','주동과 평가 자료 구분이 다릅니다.')
        if row['id'] not in used:
            # Rerun P04 checks, rather than trust a stored ready flag or supplied totals.
            validated=profile_checks.get(row['id']) or evaluate_template(TemplateInput(expected_revision=project['revision'],**row['input']),template_project)
            if not validated['can_use_for_geometry_generation']: fail('TEMPLATE_INCOMPLETE','미완성 주동 버전은 평가에 사용할 수 없습니다.')
            if row.get('project_scope_sha256')!=canonical_hash(project['business_scope']): fail('TEMPLATE_SCOPE','주동의 사업범위 버전이 달라 재검토가 필요합니다.')
            used[row['id']]=(row,validated)
        raw,validated=used[row['id']];template=validated['input']
        if placement.rotation_deg not in template['allowed_rotations_deg']: fail('ROTATION_NOT_ALLOWED','주동에 등록한 회전만 사용할 수 있습니다.')
        ref=template['reference_point']
        def move(g):
            nonlocal transformed_vertices
            g=affinity.rotate(g,placement.rotation_deg,origin=tuple(ref))
            g=affinity.translate(g,placement.x_m-ref[0],placement.y_m-ref[1])
            transformed_vertices+=sum(len(p.exterior.coords)+sum(len(r.coords) for r in p.interiors) for p in (g.geoms if hasattr(g,'geoms') else [g]))
            if transformed_vertices>POLICY['max_transformed_vertices']: fail('EVALUATION_LIMIT','변환 도형의 점 수가 평가 입력 한도를 초과했습니다.')
            return g
        plans={p['id']:p for p in template['plans']};geoms={p['id']:move(polygon(p['outline'])) for p in template['plans']}
        outlines=[];coverage_parts=[];far_area=0;drawing_plans={}
        for f in template['floors']:
            if len(floor_rows)>=POLICY['max_floor_instances']: fail('EVALUATION_LIMIT','층 인스턴스 입력 한도를 초과했습니다.')
            plan=plans[f['plan_id']];g=geoms[plan['id']];outlines.append(g)
            if transient_trial or data.data_class=='REAL':
                from .plan_drawing import components as drawing_components
                if plan['id'] not in drawing_plans:
                    drawing_plans[plan['id']]={'id':plan['id'],'floor_nos':[],'residential_floor_count':0,
                                              'outline':mapping(g),'components':drawing_components(plan,polygon,move)}
                drawing_plans[plan['id']]['floor_nos'].append(f['floor_no'])
                drawing_plans[plan['id']]['residential_floor_count']+=int(f['kind']=='RESIDENTIAL')
            z0=placement.base_elevation_m+f['elevation_m'];z1=z0+f['height_m'];prisms.append((placement.id,g,z0,z1))
            components=[('UNIT',u) for u in plan['units']]+[('CORE',c) for c in plan['cores']]+[(p['kind'],p) for p in plan['parts']]
            area=0
            for kind,element in components:
                local=polygon(element['geometry'])
                if ctx and ctx.area_policy:
                    if kind in ctx.area_policy.coverage_components: coverage_parts.append(move(local))
                    if kind in ctx.area_policy.far_components_by_floor_kind[f['kind']]: area+=local.area
            for u in plan['units']:
                dwellings.append({'id':f'{placement.id}/{f["floor_no"]}/{u["id"]}','building_id':placement.id,
                                  'type_label':u['type_label'],'exclusive_area_m2':u['exclusive_area_m2']})
            floor_rows.append({'building_id':placement.id,'floor_no':f['floor_no'],'kind':f['kind'],'plan_id':f['plan_id'],
                               'z_bottom_m':z0,'z_top_m':z1,'outline_area_m2':g.area,
                               'far_basis_m2':area if ctx and ctx.area_policy else None,'unit_counts':unit_counts(plan['units'])})
            far_area+=area
        envelope=unary_union(outlines)
        world.append({'id':placement.id,'template_version_id':row['id'],'geometry':envelope,
                      'height_m':max(f['elevation_m']+f['height_m'] for f in template['floors'])-min(f['elevation_m'] for f in template['floors']),
                      'storeys':len(template['floors']),'coverage_geometry':unary_union(coverage_parts) if coverage_parts else None,'far_area':far_area,
                      'drawing_plans':list(drawing_plans.values())})
    # Vertex budget is per original packet; reset before context geometry after template revalidation.
    budget[0]=0
    site=None;site_ready=False;coordinate_system=None
    if ctx:
        site=polygon(ctx.site_geometry) if ctx.site_geometry else None;coordinate_system=ctx.coordinate_system
        source_ok=ctx.source.as_of is not None and ctx.source.source_accuracy_m is not None
        check('CONTEXT_SOURCE','PASS' if source_ok else 'UNKNOWN','독자 시험 자료의 기준일·좌표 정확도 기록' if source_ok else '시험 원자료의 기준일 또는 정확도 미정')
        site_ready=site is not None and source_ok
    elif boundary and project['site']['boundary_is_current']:
        site=polygon(boundary['calculation']['geometry']);coordinate_system=boundary['calculation']['crs']
        site_ready=boundary['status']=='GEOMETRY_REVIEWED' and not transient_trial
    if transient_trial:
        check('TRANSIENT_TRIAL_SCOPE','UNKNOWN','현재 실제 필지 위 합성 주동의 일시 기하 시험. 저장·실대지 검증·법규 적합 승인 아님',
              details={'can_persist':False,'boundary_data_class':'REAL','template_data_class':'SYNTHETIC_TEST'})
    check('SITE_INPUT','PASS' if site_ready else 'UNKNOWN','시험 또는 현재 사업경계의 기하 준비 상태. 법정 산정 면적과 별개',site.area if site is not None else None)
    if project['data_class']=='REAL':
        from .design_orientation import evaluate as orientation_evaluate,north_at
        orientation_rows=[{'building_id':p.id,**orientation_evaluate(used[p.template_version_id][1]['input'],p.rotation_deg,north_at(site,coordinate_system))} for p in data.placements]
        orientation_status='FAIL' if any(r['status']=='FAIL' for r in orientation_rows) else 'UNKNOWN' if any(r['status']=='UNKNOWN' for r in orientation_rows) else 'PASS'
        check('USER_WINDOW_ORIENTATION',orientation_status,'모든 주거세대 주채광창에 북향 성분 없음. 정동·정서 허용. 사용자 계획조건이며 법규 판정과 별개',details=orientation_rows)
        for rule_id,reason in [('DAYLIGHT_BOUNDARY','채광창 직각방향의 법적 인접 대지경계·높이 기준 연결 전'),
                               ('NORTH_SUNLIGHT','정북 방향의 경계·용도지역·고저차·예외와 부분 높이별 거리 연결 전')]:
            check(rule_id,'UNKNOWN',reason)
    envelopes=unary_union([w['geometry'] for w in world])
    outside=[{'building_id':w['id'],'outside_area_m2':w['geometry'].difference(site).area} for w in world if site is not None and not site.covers(w['geometry'])]
    check('CONTAINMENT','UNKNOWN' if site is None else 'FAIL' if outside else 'PASS','모든 층 외곽 투영의 사업경계 포함. 홀·분리 영역 유지',details=outside)
    collisions=[];pairs=[]
    for i,a in enumerate(world):
        for b in world[i+1:]:
            dist=a['geometry'].distance(b['geometry']);pairs.append({'a':a['id'],'b':b['id'],'distance_m':dist})
            if a['geometry'].intersects(b['geometry']): collisions.append({'a':a['id'],'b':b['id'],'overlap_m2':a['geometry'].intersection(b['geometry']).area})
    check('COLLISION','FAIL' if collisions else 'PASS','투영 외곽의 겹침·접촉은 충돌. 수직 분리로 완화하지 않음',details=collisions)
    separation_model=None
    if transient_trial and project.get('trial_separation_policy'):
        from .separation_bridge import evaluate_layout
        separation_model=evaluate_layout(data.placements,versions,project['trial_separation_policy'])
        check('SEPARATION_MODEL',separation_model['model_status'],
              '조례 일반기준의 조건부 벽면별 인동거리 모델 검사. 예외·지구계획·법정 높이 미검수로 실제 법규 판정은 UNKNOWN',
              evidence=project['trial_separation_policy']['sources'],details=separation_model)
    rule_map={r.kind:r for r in ctx.rules} if ctx else {}
    values={'HEIGHT':max(w['height_m'] for w in world),'STOREYS':max(w['storeys'] for w in world),
            'BUILDING_SEPARATION':min((p['distance_m'] for p in pairs),default=None),
            'BOUNDARY_SETBACK':min(w['geometry'].distance(site.boundary) for w in world) if site is not None else None}
    roads=[polygon(g) for g in ctx.roads] if ctx and ctx.roads is not None else None
    values['ROAD_SETBACK']=min((w['geometry'].distance(r) for w in world for r in roads),default=None) if roads is not None else None
    buildable=polygon(ctx.buildable_geometry) if ctx and ctx.buildable_geometry else None
    coverage=unary_union([w['coverage_geometry'] for w in world if w['coverage_geometry'] is not None]).area if ctx and ctx.area_policy else None
    far=sum(w['far_area'] for w in world) if ctx and ctx.area_policy else None
    basis=ctx.regulatory_site_area_m2 if ctx else project['site']['site_area_m2']
    values.update(COVERAGE=coverage/basis*100 if coverage is not None and basis else None,FAR=far/basis*100 if far is not None and basis else None)
    facility_result=[];parking=None
    if ctx:
        for label,seq in [('부대시설',[f.id for f in ctx.facilities or []]),('시설 기준',[f.kind for f in ctx.facility_needs]),('비주거 용도',[u.id for u in ctx.other_uses]),('일조 관측점',[p.id for p in ctx.sun_probes])]:
            if len(seq)!=len(set(seq)): fail('CONTEXT_DUPLICATE',label+' ID가 중복됐습니다.')
    for kind in KINDS:
        rule=rule_map.get(kind)
        ev=rule.evidence.model_dump(mode='json') if rule and rule.evidence else None
        if rule is None or rule.applicability=='UNKNOWN' or ev is None:
            check(kind,'UNKNOWN','적용성·근거·기준일·적용범위·판정 절차 미확정',evidence=ev);continue
        if rule.applicability=='NOT_APPLICABLE':
            check(kind,'NOT_APPLICABLE',rule.reason,evidence=ev);continue
        if kind=='USE_ELIGIBILITY':
            check(kind,'UNKNOWN' if rule.allowed is None else 'PASS' if rule.allowed else 'FAIL','입지 허용의 명시 시험 조건 · '+rule.reason,rule.allowed,evidence=ev)
        elif kind in values:
            value=values[kind]
            if kind=='BUILDING_SEPARATION' and len(world)==1:
                check(kind,'NOT_APPLICABLE','배치 주동 1개로 동간 비교쌍 없음',evidence=ev);continue
            status='UNKNOWN'
            if value is not None and rule.value is not None:
                minimum=kind in {'BOUNDARY_SETBACK','ROAD_SETBACK','BUILDING_SEPARATION'}
                passed=value+1e-7>=rule.value if minimum else value<=rule.value+1e-7
                # Distance zero outside the site cannot become a valid setback, even at a zero threshold.
                if kind=='BOUNDARY_SETBACK' and outside: passed=False
                if kind=='ROAD_SETBACK' and any(w['geometry'].intersection(r).area>1e-8 for w in world for r in roads): passed=False
                status='PASS' if passed else 'FAIL'
            reason=rule.reason
            if kind=='HEIGHT': reason+=' · 최저층 바닥~최상층 상단의 모델 높이. 법정 지표면·지붕 최고높이 아님'
            check(kind,status,reason,value,rule.value,ev)
        elif kind=='BUILDING_LINE':
            check(kind,'UNKNOWN' if buildable is None else 'PASS' if buildable.covers(envelopes) else 'FAIL',rule.reason,evidence=ev,
                  details={'outside_buildable_m2':envelopes.difference(buildable).area} if buildable is not None else None)
        elif kind=='FACILITIES':
            if not ctx.facility_needs or ctx.facilities is None:
                check(kind,'UNKNOWN','적용되는 시설별 기준 또는 계획 시설 도형 미정',evidence=ev);continue
            for need in ctx.facility_needs:
                if len(dwellings)<need.min_dwelling_trigger:
                    facility_result.append({'kind':need.kind,'status':'NOT_APPLICABLE','trigger':need.min_dwelling_trigger,'reason':'세대수 적용 문턱 미도달'});continue
                gs=[polygon(f.geometry) for f in ctx.facilities if f.kind==need.kind]
                g=unary_union(gs);required=need.base_area_m2+need.per_dwelling_area_m2*len(dwellings)
                conflicts=any(g.intersects(w['geometry']) for w in world)
                within=(g.is_empty or site.covers(g)) if site is not None else None
                valid=within and not conflicts
                facility_result.append({'kind':need.kind,'status':'UNKNOWN' if site is None else 'PASS' if valid and g.area+1e-7>=required else 'FAIL',
                                        'required_m2':required,'provided_union_m2':g.area,'collision':conflicts,'within_site':within})
            states={f['status'] for f in facility_result}
            check(kind,'FAIL' if 'FAIL' in states else 'UNKNOWN' if 'UNKNOWN' in states else 'NOT_APPLICABLE' if states=={'NOT_APPLICABLE'} else 'PASS',rule.reason,evidence=ev,details=facility_result)
        elif kind=='PARKING_DEMAND':
            if ctx.parking_policy:
                parking=parking_demand(ctx.parking_policy,dwellings,ctx.other_uses,{w['id'] for w in world})
            check(kind,'PASS' if parking and parking['total_required'] is not None else 'UNKNOWN','필요대수 산식의 계산 가능 상태. 주차 공급 충족 판정이 아님',parking['total_required'] if parking else None,evidence=ev,details=parking)
        else:
            check(kind,'UNKNOWN',('연속시간·기준일·주변 건물·지형을 포함한 법정 일조 판정은 미구현. 표본 광선은 진단값' if kind=='SUNLIGHT' else '소방·피난·무장애 접근의 상세 규칙 미구현. 주동 코어 연결만으로 통과시키지 않음'),evidence=ev)
    counts=unit_counts(dwellings)
    grouped={}
    for p in data.placements: grouped[p.template_version_id]=grouped.get(p.template_version_id,0)+1
    mix=mix_result([{**v,**validated} for v,validated in used.values()],MixCheck(selections=[{'version_id':k,'count':v} for k,v in grouped.items()],
                   policy=conditions.mix_policy if conditions else ctx.mix_policy if ctx else project['library']['integer_policy'],
                   targets=conditions.mix_targets if conditions else None,
                   require_targets=conditions is not None,
                   tolerance_percentage_points=conditions.mix_tolerance_percentage_points if conditions else ctx.mix_tolerance_percentage_points if ctx else None))
    check('MIX','PASS' if mix['status']=='MATCH' else 'FAIL' if mix['status']=='MISMATCH' else 'UNKNOWN',
          '사업별 세대수 구성 조건. 계획·시험 정책은 법정 승인으로 승격하지 않음' if conditions else '59/84 세대수 구성. 시험 정책은 실제 승인으로 승격하지 않음',details=mix)
    if conditions is not None:
        maximum=conditions.maximum_exclusive_area_m2
        unknown_area=[u['id'] for u in dwellings if u['exclusive_area_m2'] is None]
        too_large=[u['id'] for u in dwellings if maximum is not None and u['exclusive_area_m2'] is not None and D(str(u['exclusive_area_m2'])) > D(str(maximum))]
        check('PLANNING_EXCLUSIVE_AREA','FAIL' if too_large else 'UNKNOWN' if maximum is None or unknown_area else 'PASS',
              '원입력 실제 전용면적의 계획상한 비교. 주택형 이름이나 저장된 합계를 사용하지 않음',
              max((u['exclusive_area_m2'] for u in dwellings if u['exclusive_area_m2'] is not None),default=None),maximum,
              details={'exceeded_unit_ids':too_large,'unknown_area_unit_ids':unknown_area})
        allowed=conditions.allowed_type_labels
        excluded=sorted({u['type_label'] for u in dwellings if allowed is not None and u['type_label'] not in allowed})
        check('PLANNING_UNIT_TYPES','FAIL' if excluded else 'UNKNOWN' if allowed is None else 'PASS',
              '사업 계획조건의 허용 주택형 비교',sorted(k for k,v in counts.items() if v),allowed,details={'excluded_labels':excluded})
        check('PLANNING_BRIEF','UNKNOWN','사업별 계획조건은 조건부 입력이며 법정 적용성 승인이나 실제 사업 적합성 인증이 아님',
              details={'id':project['planning_brief']['id'],'sha256':project['planning_brief']['sha256'],
                       'is_current':project['planning_brief'].get('status') == 'CONDITIONAL' and project['planning_brief'].get('is_current') is not False,'legal_approval':False})
        for key, limit, measured, meaning in [
            ('PLANNING_STOREYS',conditions.maximum_storeys,values['STOREYS'],'등록한 완성 층 프로필의 층수'),
            ('PLANNING_COVERAGE',conditions.coverage_limit_percent,envelopes.area/basis*100 if basis else None,'투영 외곽 합집합/명시 산정대지면적의 기획 비율'),
            ('PLANNING_FAR',conditions.far_limit_percent,values['FAR'],'명시 면적정책의 층별 원장/산정대지면적 비율')]:
            check(key,'UNKNOWN' if limit is None or measured is None else 'PASS' if measured <= limit else 'FAIL',
                  meaning+'의 계획조건 비교. 법정 면적·높이 산정 승인 아님',measured,limit)
    if ctx and ctx.other_uses:
        # Additional use figures are parking declarations, not spatial floor/GFA allocations.
        check('OTHER_USE_AREA','UNKNOWN','비주거 용도의 주차 산정 면적만 선언됨. 층별 형상·법규 면적 포함 관계는 별도 검토')
    states=[r['status'] for r in checks]
    overall='FAIL' if 'FAIL' in states else 'UNKNOWN' if 'UNKNOWN' in states else 'PASS'
    deps=dependencies(project)
    plan_view={}
    if transient_trial and overall!='FAIL':
        from .plan_drawing import drawing
        plan_view={'plan_view':drawing(world,floor_rows,dwellings,site,buildable,coordinate_system,
                                     data.placements,versions,project.get('trial_separation_policy'),separation_model)}
    result = ({'transient_trial':True,'mode':'TRANSIENT_ONLY','can_persist':False,
             'retention':{'can_persist':False,'mode':'TRANSIENT_ONLY'},
             'template_data_class':'SYNTHETIC_TEST','legal_status':'UNKNOWN'} if transient_trial else {}) | plan_view | ({'separation_model':separation_model} if separation_model is not None else {}) | {'policy':POLICY,'candidate_key':data.candidate_key,'name':data.name,'data_class':data.data_class,
            'status':overall,'hard_feasible':False if overall=='FAIL' else None if overall=='UNKNOWN' else True,
            'result_level':'GEOMETRY_ONLY' if data.data_class=='SYNTHETIC_TEST' else 'CONDITIONAL',
            'can_generate_suitable_actual_candidate':False,'actual_site_verified':False,'regulatory_status':'UNKNOWN',
            'score_can_override_failure':False,'optimality_claim':None,'input':data.model_dump(mode='json',exclude={'expected_revision'}),
            'dependencies':deps,'dependencies_sha256':canonical_hash(deps),
            'template_versions':[{'id':v['id'],'sha256':next(q['sha256'] for q in source_versions if q['id']==v['id'])} for v,_ in used.values()],
            'coordinate_system':coordinate_system,'checks':checks,'scope_table':[{'rule_id':r['rule_id'],'status':r['status'],'procedure':r['reason']} for r in checks],
            'ledger':{'unit_counts':counts,'total_units':len(dwellings),'exclusive_area_m2':sum(u['exclusive_area_m2'] for u in dwellings),
                      'gross_footprint_union_m2':envelopes.area,'regulatory_site_area_m2':basis,
                      'test_coverage_basis_m2':coverage,'test_far_basis_m2':far,'test_coverage_pct':values['COVERAGE'],'test_far_pct':values['FAR'],
                      'regulatory_coverage_pct':None,'regulatory_far_pct':None,'floors':floor_rows,'parking_demand':parking,
                      'actual_valid_parking_capacity':None},
            'shadow_diagnostics':sampled_shadows(ctx,prisms) if ctx else [],
            'shadow_limits':'명시한 이산 표본 광선과 불투명 층 외곽만 검사. 필로티도 불투명 외곽으로 단순화. 연속시간·지형·지붕·주변 건물 미검증.',
            'display':{'site':mapping(site) if site is not None else None,
                       'buildings':[{'id':w['id'],'geometry':mapping(w['geometry']),'height_m':w['height_m']} for w in world],
                       'roads':[mapping(g) for g in roads] if roads is not None else [],'buildable':mapping(buildable) if buildable is not None else None},
            'structural_safety_status':'NOT_EVALUATED','parking_supply_status':'NOT_EVALUATED',
            'unknown_reasons':[r['rule_id']+': '+r['reason'] for r in checks if r['status']=='UNKNOWN']}
    if data.floor_profiles:
        result['floor_composition_review']='SYSTEM_PROPOSAL_NOT_OWNER_REVIEWED'
    if data.data_class=='REAL' and not transient_trial:
        from .real_rules import apply
        result=apply(result,project,versions)
        if result['status']!='FAIL':
            from .plan_drawing import drawing
            result['plan_view']=drawing(world,floor_rows,dwellings,site,buildable,coordinate_system,
                                      data.placements,versions,None,None)
            view=result['plan_view'];view['data_class']='REAL'
            view['metrics']['parking_required']=(result['ledger']['parking_demand'] or {}).get('total_required')
            view['metrics']['parking_basis']='OWNER_REVIEWED_CONDITIONAL' if project.get('real_rules') else 'UNKNOWN'
            view['notes'].append('실제 주동 등록 형상을 사용한 조건부 검토입니다. 계산조건 적용과 법규 적합 승인·실제 공급은 구분합니다.')
            view['sha256']=canonical_hash({k:v for k,v in view.items() if k!='sha256'})
    return result
