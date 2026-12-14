"""P08 independent model checks. No solver score or claimed capacity is accepted."""
import copy
import json
import math
from datetime import date
from dataclasses import dataclass
from shapely.geometry import box,Point,LineString,mapping
from shapely.ops import unary_union
from .geometry import _geometry,GeometryError,canonical_hash
from .parking_models import ParkingContextInput,Candidate
from .parking_motion import trace,body

POLICY={'version':'parking-single-level-5','angles_deg':[90],'motion':'rear_axle_constant_curvature',
        'sweep_bound':'nearest_sample_Lipschitz_envelope','maximum_stalls':60,'maximum_trace_samples':30000,
        'actual_statutory_capacity_enabled':False,'structural_safety_status':'NOT_EVALUATED'}
EPS=1e-7

def requirement_status(required, provided, quotas):
    # A known shortage remains a failure even when another obligation is unknown.
    if required is not None and provided<required or any(q['status']=='FAIL' for q in quotas):
        return 'FAIL'
    return 'UNKNOWN' if required is None or any(q['status']=='UNKNOWN' for q in quotas) else 'PASS'

@dataclass(frozen=True)
class FloorAccess:
    """Internal P09 adapter: flat floor portals, not a claim of ground connectivity."""
    entry_xy:tuple[float,float]
    exit_xy:tuple[float,float]

def plain(x):return json.loads(json.dumps(x,ensure_ascii=False,allow_nan=False))
def problem(code,message,status=422):raise GeometryError(code,message,status)
def intersects(a,b):return a.intersection(b).area>EPS
def rect(g):
    if g.geom_type!='Polygon' or len(g.interiors) or len(g.exterior.coords)!=5:return None
    x,y,X,Y=g.bounds
    if abs(g.area-(X-x)*(Y-y))>EPS:return None
    return x,y,X,Y

def dimensional_policy(data):
    return data.real_policy if data.data_class=='REAL' else data.assumptions

def context_result(data,selection,*,integrated=False):
    ready=[]
    if data.selected_layout_id!=selection['id'] or data.selected_layout_version!=selection['version'] or data.selected_layout_sha256!=selection['sha256']:
        problem('SELECTION_REFERENCE','선택 지상의 ID·버전·해시가 다릅니다.',409)
    if data.data_class!=selection['data_class'] or data.source.data_class!=data.data_class:problem('PARKING_CLASS','자료 구분이 선택 지상과 다릅니다.')
    if data.source.retention!='USER_OWNED' or any(k in (data.source.provider+' '+data.source.reference).lower() for k in ['vworld','브이월드','eum','토지이음']):
        problem('PARKING_RETENTION','보관 권한이 있는 직접 작성·소유 자료만 지하 입력으로 저장하세요.')
    if data.coordinate_system!=selection['site_reference']['coordinate_system']:problem('PARKING_CRS','선택 지상과 같은 미터 좌표계를 사용하세요.')
    if data.assumptions and data.data_class!='SYNTHETIC_TEST':problem('TEST_CONTEXT_REAL','합성 주차 가정은 실제 프로젝트에 넣지 않습니다.')
    if data.real_policy:
        policy=data.real_policy
        reference=selection.get('dependencies',{}).get('legal_reference_date')
        if reference is None:ready.append('고정 지상 법규 검토 기준일 미정')
        else:
            reference=date.fromisoformat(reference)
            if policy.effective_from and (reference<policy.effective_from or policy.effective_to and reference>policy.effective_to):
                problem('REAL_POLICY_EFFECTIVE','주차 정책의 시행기간이 고정 지상 기준일에 적용되지 않습니다.')
            if policy.source.as_of is not None and policy.source.as_of>reference:problem('REAL_POLICY_SOURCE_DATE','고정 지상 기준일 이후의 원자료를 적용할 수 없습니다.')
        if data.data_class!='REAL':problem('REAL_POLICY_CLASS','실제 기획 기준은 합성 시험 입력과 구분합니다.')
        if policy.selected_layout_sha256!=selection['sha256']:problem('REAL_POLICY_SELECTION','주차 기획 기준이 고정 지상 선택과 다릅니다.',409)
        src=policy.source
        if src.data_class!='REAL' or src.retention!='USER_OWNED' or any(k in (src.provider+' '+src.reference).lower() for k in ['vworld','브이월드','eum','토지이음','synthetic']):
            problem('REAL_POLICY_SOURCE','보관 권한이 있는 실제 기획 검토 기록이 필요합니다.')
        if src.as_of is None:problem('REAL_POLICY_DATE','기획 기준의 원자료 기준일이 필요합니다.')
        evidence=[policy.evidence,*[s.evidence for s in policy.spaces]]
        if any('synthetic' in (e.reference+' '+e.scope).lower() or '합성 시험' in e.scope for e in evidence):
            problem('REAL_POLICY_TEST_SOURCE','합성 시험의 치수 근거를 실제 기획 기준으로 바꾸어 표시할 수 없습니다.')
    allowed_core_reviews={'OWNER_REVIEWED_PLANNING','GENERATED_PLANNING_PROPOSAL'} if data.data_class=='REAL' else {'SYNTHETIC_ASSUMPTION'}
    if any(c.review not in allowed_core_reviews for c in data.core_connections or []):
        problem('CORE_REVIEW_CLASS','코어 연결 검토 기록의 실제/시험 구분이 다릅니다.')
    rules_policy=dimensional_policy(data)
    budget=[0]
    def geom(g):
        result,_=_geometry(plain(g),budget)
        if not math.isfinite(result.area) or max(abs(v) for v in result.bounds)>10000000:problem('PARKING_COORDINATES','도형 범위·유한 면적을 확인하세요.')
        return result
    if data.real_policy:
        policy=data.real_policy
        if policy.reviewed_on is None or policy.effective_from is None:ready.append('주차 정책 검토일·적용 시작일 미정')
        else:
            if policy.source.as_of>policy.reviewed_on or not policy.effective_from<=policy.reviewed_on or policy.effective_to and policy.reviewed_on>policy.effective_to:
                problem('REAL_POLICY_DATE','원자료 시점·시행기간과 정책 검토일이 맞지 않습니다.')
            if any(e.reference_date!=policy.reviewed_on for e in [policy.evidence,*[s.evidence for s in policy.spaces]]):
                problem('REAL_POLICY_DATE','종류별 치수 근거의 검토일이 현재 주차 정책 검토일과 다릅니다.')
        if not policy.parcel_ids or set(policy.parcel_ids)!=set(selection['site_reference'].get('selected_parcel_ids',[])):
            ready.append('주차 정책의 선택 필지 전체 적용범위 확인 필요')
    for key in ['envelope','floor_z_m','ceiling_z_m','ground_z_m','maximum_depth_m','vehicle','structure','walkway_geometry','core_connections']:
        if getattr(data,key) is None:ready.append(key+' 미정')
    if rules_policy is None:ready.append(('실제 주차 기획 기준' if data.data_class=='REAL' else 'assumptions')+' 미정')
    if data.source.as_of is None or data.source.source_accuracy_m is None:ready.append('원자료 기준일·정확도 미정')
    if not integrated and ({r.role for r in data.ramps}!={'ENTRY','EXIT'} or len(data.ramps)!=2):ready.append('독립 진입·진출 램프 필요')
    if not data.aisles:ready.append('차로 미정')
    if rules_policy:
        for r in rules_policy.spaces:
            if r.kind=='ACCESSIBLE' and r.access_width_m<=0:ready.append('시험 접근 공간 폭 미정')
            if r.kind=='EV' and None in [r.equipment_width_m,r.equipment_depth_m,r.equipment_reach_m]:ready.append('시험 충전 설비 치수/도달거리 미정')
    envelope=geom(data.envelope) if data.envelope else None
    if envelope and selection['scene']['site'] and not geom(selection['scene']['site']).covers(envelope):problem('BASEMENT_SITE','허용 지하 외곽이 선택 대지 밖입니다.')
    if None not in [data.floor_z_m,data.ceiling_z_m,data.ground_z_m,data.maximum_depth_m]:
        if not data.floor_z_m<data.ceiling_z_m<=data.ground_z_m or not 0<data.ground_z_m-data.floor_z_m<=data.maximum_depth_m:
            problem('BASEMENT_LEVEL','층 기준고·천장·지상·최대 깊이의 유한 범위를 확인하세요.')
    cores={}
    for f in selection['scene']['floors']:
        for c in f['cores']:
            cores.setdefault((f['building_id'],c['id']),{'building_id':f['building_id'],**copy.deepcopy(c)})
    connections=data.core_connections or []
    if len({(c.building_id,c.core_id) for c in connections})!=len(connections):problem('CORE_DUPLICATE','중복 코어 연결')
    if set(cores)!={(c.building_id,c.core_id) for c in connections}:ready.append('모든 고정 코어의 지하 연결 가정 필요')
    for c in connections:
        core=cores.get((c.building_id,c.core_id))
        if not core:problem('CORE_REFERENCE','선택 지상에 없는 코어입니다.')
        if core.get('entrance') is None or math.dist(c.walkway_point,core['entrance'])>EPS:problem('CORE_MOVED','고정 코어 출입점을 옮길 수 없습니다.')
        if c.floor_z_m!=data.floor_z_m or (core.get('basement_level_m') is not None and abs(core['basement_level_m']-c.floor_z_m)>EPS):problem('CORE_LEVEL','코어 연결 레벨이 고정 자료와 다릅니다.')
    reservations=[]
    if data.structure:
        reservations=[r.model_dump(mode='json') for r in data.structure.reservations]
        grid=data.structure.grid
        if grid:
            if len(set(grid.x_positions_m))!=len(grid.x_positions_m) or len(set(grid.y_positions_m))!=len(grid.y_positions_m):problem('STRUCTURE_GRID','중복 격자 좌표')
            for i,x in enumerate(grid.x_positions_m):
                for j,y in enumerate(grid.y_positions_m):
                    reservations.extend([{'id':f'grid_c_{i}_{j}','kind':'COLUMN','geometry':mapping(box(x-grid.column_width_m/2,y-grid.column_depth_m/2,x+grid.column_width_m/2,y+grid.column_depth_m/2)),
                                          'z_bottom_m':data.floor_z_m,'z_top_m':data.ceiling_z_m},
                                         {'id':f'grid_f_{i}_{j}','kind':'FOUNDATION','geometry':mapping(box(x-grid.foundation_width_m/2,y-grid.foundation_depth_m/2,x+grid.foundation_width_m/2,y+grid.foundation_depth_m/2)),
                                          'z_bottom_m':grid.foundation_bottom_m,'z_top_m':grid.foundation_top_m}])
    if len({r['id'] for r in reservations})!=len(reservations):problem('RESERVATION_ID','예약 형상의 ID가 중복됩니다.')
    for r in reservations:
        g=geom(r['geometry'])
        if r['z_bottom_m'] is None or r['z_top_m'] is None:
            ready.append('구조 예약 z 범위 미정');continue
        if r['z_bottom_m']>=r['z_top_m']:problem('RESERVATION_Z','예약 형상의 z 범위를 확인하세요.')
        if envelope and not envelope.covers(g):problem('RESERVATION_OUTSIDE','구조 예약은 허용 외곽 안에 있어야 합니다.')
    for a in data.aisles:
        if envelope and not envelope.covers(geom(a.geometry)):problem('AISLE_CONTAINMENT','차로가 허용 지하 외곽 밖입니다.')
    if len({a.id for a in data.aisles})!=len(data.aisles):problem('AISLE_ID','중복 차로 ID')
    for r in data.ramps:
        if r.opening_geometry:geom(r.opening_geometry)
    if data.walkway_geometry and envelope and not envelope.covers(geom(data.walkway_geometry)):problem('WALKWAY_CONTAINMENT','보행 공간이 허용 지하 외곽 밖입니다.')
    supports=[geom(r['geometry']) for r in reservations if r['kind'] in ['COLUMN','WALL']]
    core_support_review=[]
    for (bid,cid),core in cores.items():
        g=geom(core['geometry']);distance=min((g.distance(s) for s in supports),default=None)
        core_support_review.append({'building_id':bid,'core_id':cid,'nearest_support_projection_distance_m':distance,
          'transfer_suspected':None if distance is None else distance>EPS,'status':'UNKNOWN',
          'reason':'기둥/벽 예약과 코어 투영 비교만 수행. 실제 하중 전달·전이 필요성·안전은 전문 검토 전'})
    return plain({'input':data.model_dump(mode='json',exclude={'expected_revision'}),'policy':POLICY,
                  'readiness':'NEEDS_INPUT' if ready else ('READY_CONDITIONAL_MODEL' if data.data_class=='REAL' else 'READY_TEST_MODEL'),'missing':ready,'cores':list(cores.values()),
                  'structure':{'assumptions':data.structure.model_dump(mode='json') if data.structure else None,
                    'reservations':reservations,'structural_safety_status':'NOT_EVALUATED','transfer_status':'UNKNOWN',
                    'core_support_review':core_support_review,
                    'excavation_volume_m3':None,'excavation_reason':'지형·지반·산식 미검수. 평면×깊이를 확정 굴착량으로 사용하지 않음'}})

def evaluate_parking(context,candidate,selection,*,floor_access:FloorAccess|None=None):
    raw=ParkingContextInput(expected_revision=1,**context['input']);ctx=context_result(raw,selection,integrated=floor_access is not None)
    rules_policy=dimensional_policy(raw)
    if ctx['missing']:problem('PARKING_NEEDS_INPUT',' / '.join(ctx['missing']),409)
    budget=[0];geom=lambda g:_geometry(plain(g),budget)[0]
    envelope=geom(raw.envelope);walkway=geom(raw.walkway_geometry);rules={r.kind:r for r in rules_policy.spaces};vehicle=raw.vehicle
    reservations=ctx['structure']['reservations'];core_geoms=[geom(c['geometry']) for c in ctx['cores']]
    obstacles=[(r,geom(r['geometry'])) for r in reservations]
    driving_obstacles=core_geoms+[g for r,g in obstacles if r['z_bottom_m']<raw.floor_z_m+max(vehicle.height_m,rules_policy.minimum_headroom_m)+vehicle.clearance_m and r['z_top_m']>raw.floor_z_m+EPS]
    blocked=unary_union(driving_obstacles+[walkway])
    aisles={a.id:(a,geom(a.geometry)) for a in raw.aisles};aisle_union=unary_union([g for a,g in aisles.values()])
    entry=next((r for r in raw.ramps if r.role=='ENTRY'),None);exit=next((r for r in raw.ramps if r.role=='EXIT'),None)
    ramps=[]
    for r in ([] if floor_access else [entry,exit]):
        nodes=r.centerline;points=[p[:2] for p in nodes];line=LineString(points);g=line.buffer(r.width_m/2,cap_style='square');errors=[]
        deltas=[(b[0]-a[0],b[1]-a[1],b[2]-a[2]) for a,b in zip(nodes,nodes[1:])]
        if any(abs(dy)>EPS or dx<=0 for dx,dy,dz in deltas):errors.append('SUPPORTED_STRAIGHT_EAST_RAMP')
        slopes=[dz/math.hypot(dx,dy) if math.hypot(dx,dy)>EPS else math.inf for dx,dy,dz in deltas]
        if any(abs(s)>rules_policy.maximum_ramp_slope+EPS for s in slopes):errors.append('RAMP_SLOPE')
        if any(abs(b-a)>rules_policy.maximum_grade_break+EPS for a,b in zip([0]+slopes,slopes+[0])):errors.append('RAMP_GRADE_BREAK')
        zs=[p[2] for p in nodes]
        expected_z=[raw.ground_z_m,raw.floor_z_m] if r.role=='ENTRY' else [raw.floor_z_m,raw.ground_z_m]
        if abs(zs[0]-expected_z[0])>EPS or abs(zs[-1]-expected_z[1])>EPS or min(zs)<raw.floor_z_m-EPS or max(zs)>raw.ground_z_m+EPS:errors.append('RAMP_LEVEL')
        if r.width_m<max(rules_policy.minimum_aisle_width_m,vehicle.width_m+2*vehicle.clearance_m):errors.append('RAMP_WIDTH')
        if not envelope.covers(g):errors.append('RAMP_CONTAINMENT')
        if intersects(g,blocked):errors.append('RAMP_RESERVATION')
        pitch_bound=max(vehicle.rear_overhang_m,vehicle.wheelbase_m+vehicle.front_overhang_m)*rules_policy.maximum_ramp_slope
        if any(rz['z_bottom_m']<max(zs)+vehicle.height_m+vehicle.clearance_m+pitch_bound and rz['z_top_m']>min(zs)-pitch_bound and intersects(g,rzg) for rz,rzg in obstacles):errors.append('RAMP_3D_RESERVATION')
        if r.opening_geometry is None:errors.append('RAMP_OPENING_UNKNOWN')
        elif not geom(r.opening_geometry).covers(g):errors.append('RAMP_SLAB_CLEARANCE')
        portal=Point(points[-1] if r.role=='ENTRY' else points[0])
        if not aisle_union.covers(portal):errors.append('RAMP_DISCONNECTED')
        ramps.append({'id':r.id,'role':r.role,'status':'FAIL' if errors else 'PASS','reasons':errors,'geometry':mapping(g),'centerline':nodes,'slopes':[s if math.isfinite(s) else None for s in slopes]})
    entry_xy=floor_access.entry_xy if floor_access else entry.centerline[-1][:2]
    exit_xy=floor_access.exit_xy if floor_access else exit.centerline[0][:2]
    if floor_access:
        good=aisle_union.covers(Point(entry_xy)) and aisle_union.covers(Point(exit_xy))
        ramps=[{'id':'P09_floor_portals','role':'FLOOR_PORTALS_ONLY','status':'PASS' if good else 'FAIL','reasons':[] if good else ['PORTAL_NOT_ON_AISLE'],
                'geometry':mapping(aisle_union),'centerline':[],'slopes':[]}]
    raw_stalls=candidate.stalls
    if len({s.id for s in raw_stalls})!=len(raw_stalls):problem('STALL_ID','같은 물리 구획 ID를 중복 입력할 수 없습니다.')
    bays={s.id:geom(s.geometry) for s in raw_stalls}
    accesses={s.id:geom(s.access_geometry) for s in raw_stalls if s.access_geometry}
    chargers={s.id:geom(s.charger_geometry) for s in raw_stalls if s.charger_geometry}
    samples_budget=[0];rows=[];ramp_ok=all(r['status']=='PASS' for r in ramps)
    cores={(c['building_id'],c['id']):c for c in ctx['cores']};connections={(c.building_id,c.core_id):c for c in raw.core_connections}
    for stall in raw_stalls:
        checks=[];g=bays[stall.id]
        def check(rule,status,reason):checks.append({'rule_id':rule,'status':status,'reason':reason})
        bounds=rect(g);x,y,X,Y=g.bounds;dim_ok=bounds is not None and len(stall.kinds)==len(set(stall.kinds)) and all(k in rules for k in stall.kinds)
        if dim_ok:dim_ok=all(X-x+EPS>=rules[k].width_m and Y-y+EPS>=rules[k].depth_m for k in stall.kinds)
        check('STALL_DIMENSIONS','PASS' if dim_ok else 'FAIL','직교 90도 실제 외곽·변 길이·종류별 시험 최소 치수 비교')
        overlap=[k for k,b in bays.items() if k!=stall.id and intersects(g,b)]
        check('STALL_OVERLAP','FAIL' if overlap else 'PASS',','.join(overlap) or '다른 물리 구획과 겹치지 않음')
        hit=[r['id'] for r,o in obstacles if r['z_bottom_m']<raw.floor_z_m+max(vehicle.height_m,rules_policy.minimum_headroom_m)+vehicle.clearance_m and r['z_top_m']>raw.floor_z_m+EPS and intersects(g,o)]
        physical=envelope.covers(g) and not hit and not any(intersects(g,c) for c in core_geoms) and not intersects(g,walkway) and not intersects(g,aisle_union)
        check('STALL_RESERVATION','PASS' if physical else 'FAIL','경계·코어·구조/설비·보행·차로 간섭: '+','.join(hit))
        check('HEADROOM','PASS' if raw.ceiling_z_m-raw.floor_z_m>=max(rules_policy.minimum_headroom_m,vehicle.height_m+vehicle.clearance_m) else 'FAIL','층 z와 차량 높이·시험 유효 높이 비교. 국부 보/설비 예약도 간섭에 반영')
        access=accesses.get(stall.id);special_ok=True
        if 'ACCESSIBLE' in stall.kinds:
            ab=rect(access) if access is not None else None
            special_ok=bool(ab and 'ACCESSIBLE' in rules and ab[2]-ab[0]+EPS>=rules['ACCESSIBLE'].access_width_m and ab[1]<=y+EPS and ab[3]>=Y-EPS and (abs(ab[0]-X)<=EPS or abs(ab[2]-x)<=EPS) and not intersects(access,g))
            special_ok &= access is not None and envelope.covers(access) and not intersects(access,unary_union(driving_obstacles)) and not any(intersects(access,b) for b in bays.values())
        if 'EV' in stall.kinds:
            charger=chargers.get(stall.id)
            cb=rect(charger) if charger is not None else None;er=rules.get('EV')
            special_ok &= bool(cb and er and cb[2]-cb[0]+EPS>=er.equipment_width_m and cb[3]-cb[1]+EPS>=er.equipment_depth_m and envelope.covers(charger) and charger.distance(g)<=er.equipment_reach_m and not intersects(charger,blocked) and not intersects(charger,aisle_union) and not any(intersects(charger,b) for b in bays.values()) and not any(intersects(charger,ch) for sid,ch in chargers.items() if sid!=stall.id))
        if access is not None:special_ok &= not intersects(access,aisle_union)
        check('SPECIAL_GEOMETRY','PASS' if special_ok else 'FAIL','접근 공간/충전 장비의 실제 형상·거리·비중첩 시험. 라벨만으로 통과하지 않음')
        key=(stall.core_building_id,stall.core_id);connection=connections.get(key);core=cores.get(key);walk_ok=False
        if stall.walk_path and len(stall.walk_path)>=2 and core and connection:
            route=LineString(stall.walk_path);strip=route.buffer(rules_policy.minimum_walkway_width_m/2,cap_style='flat')
            support=unary_union([walkway,access if access is not None else g,geom(core['geometry'])])
            walk_ok=math.dist(stall.walk_path[-1],connection.walkway_point)<=EPS and route.length<=rules_policy.maximum_walk_distance_m and Point(stall.walk_path[0]).distance(access if access is not None else g)<=EPS
            walk_ok &= support.covers(strip) and not any(intersects(strip,o) for r,o in obstacles if r['z_top_m']>raw.floor_z_m and r['z_bottom_m']<raw.floor_z_m+rules_policy.minimum_headroom_m)
            walk_ok &= not any(intersects(strip,b) for b in bays.values()) and not intersects(strip,aisle_union) and not any(intersects(strip,c) for c in chargers.values())
        check('WALK_TO_FIXED_CORE','PASS' if walk_ok else 'FAIL','고정 코어 출입점까지 폭을 가진 보행 경로·길이·장애물·차량 공간 분리 검사')
        movement=[]
        own_drive=unary_union([aisle_union,g,*([geom(r['geometry']) for r in ramps] if floor_access is None else [])])
        other=unary_union([blocked,*[b for i,b in bays.items() if i!=stall.id],*chargers.values(),*[a for i,a in accesses.items() if i!=stall.id]])
        entry_end=None
        for label,path in [('ENTRY_PARK',stall.entry),('REVERSE_EXIT',stall.exit)]:
            if path is None:check(label,'UNKNOWN','차량 궤적 미제공');continue
            t=trace(path,vehicle,samples_budget);errors=[];unknown=[]
            if not t['curvature_ok']:errors.append('TURN_RADIUS')
            if label=='ENTRY_PARK':
                entry_end=t['end']
                portal=entry_xy
                if math.dist(path.start[:2],portal[:2])>EPS or abs(math.remainder(path.start[2],2*math.pi))>EPS:errors.append('ENTRY_PORTAL')
                if not g.covers(body(t['end'],vehicle).buffer(vehicle.clearance_m,join_style='mitre')) or abs(math.remainder(t['end'][2]-math.pi/2,2*math.pi))>EPS:errors.append('PARKING_POSE')
            else:
                portal=exit_xy
                if math.dist(t['end'][:2],portal[:2])>EPS or abs(math.remainder(t['end'][2],2*math.pi))>EPS:errors.append('EXIT_PORTAL')
                if entry_end:
                    parked=entry_end
                    if math.dist(path.start[:2],parked[:2])>EPS or abs(math.remainder(path.start[2]-parked[2],2*math.pi))>EPS:errors.append('POSE_DISCONTINUITY')
                if not any(s.gear=='REV' for s in path.segments):errors.append('REVERSE_NOT_TESTED')
            if not own_drive.covers(t['sweep']) or intersects(t['sweep'],other):
                direct=any(not own_drive.covers(s) or intersects(s,other) for s in t['samples'])
                (errors if direct else unknown).append('SWEPT_ENVELOPE_COLLISION' if direct else 'CONSERVATIVE_SWEEP_BOUNDARY')
            aisle=aisles.get(stall.aisle_id)
            if aisle is None:errors.append('AISLE_REFERENCE')
            else:
                used={aid for aid,(a,ag) in aisles.items() if any(ag.covers(Point(pose[:2])) for pose,gear in t['directions'])}
                if stall.aisle_id not in used:errors.append('AISLE_NOT_TRAVERSED')
                for aid in used:
                    a,ag=aisles[aid];coords=list(ag.minimum_rotated_rectangle.exterior.coords);measured=min(math.dist(coords[i],coords[i+1]) for i in range(4))
                    if measured+EPS<rules_policy.minimum_aisle_width_m:errors.append('AISLE_WIDTH:'+aid)
                    for pose,gear in t['directions']:
                        if ag.covers(Point(pose[:2])) and (a.direction=='EAST' and math.cos(pose[2])*gear<-.001 or a.direction=='WEST' and math.cos(pose[2])*gear>.001):errors.append('AISLE_DIRECTION:'+aid);break
            if not ramp_ok:errors.append('RAMP_NOT_VERIFIED')
            status='FAIL' if errors else 'UNKNOWN' if unknown else 'PASS'
            check(label,status,','.join(errors+unknown) or '연속 구간을 덮는 보수적 차체 포락선·최소 회전반경·진입/주차/후진/진출 검사 통과')
            movement.append({'kind':label,'status':status,'sweep':mapping(t['sweep']),'end_pose':t['end']})
        states=[c['status'] for c in checks];status='FAIL' if 'FAIL' in states else 'UNKNOWN' if 'UNKNOWN' in states else 'PASS'
        rows.append({'id':stall.id,'geometry':mapping(g),'kinds':list(stall.kinds),'status':status,'checks':checks,'motion':movement})
    valid=[s for s in rows if s['status']=='PASS'];counts={k:sum(k in s['kinds'] for s in valid) for k in ['GENERAL','EV','ACCESSIBLE']}
    demand=selection['evaluation']['ledger']['parking_demand'];required=demand.get('total_required') if demand else None
    quotas=[{'kind':q['kind'],'required':q['required'],'provided':counts.get(q['kind']),'status':'UNKNOWN' if q['kind'] not in counts or q['required'] is None else 'PASS' if counts[q['kind']]>=q['required'] else 'FAIL'} for q in demand.get('quotas',[])] if demand else []
    model_demand=requirement_status(required,len(valid),quotas)
    return plain({'policy':POLICY,'data_class':raw.data_class,'calculation_basis':rules_policy.basis,
          'status':'FAIL' if any(r['status']=='FAIL' for r in ramps) else 'CONDITIONAL',
          'selected_layout':{'id':selection['id'],'version':selection['version'],'sha256':selection['sha256']},
          'candidate':candidate.model_dump(mode='json'),'stalls':rows,'ramps':ramps,
          'ledger':{'raw_stall_count':len(rows),'model_verified_stall_count':len(valid),'excluded_fail_count':sum(s['status']=='FAIL' for s in rows),
                    'excluded_unknown_count':sum(s['status']=='UNKNOWN' for s in rows),'unique_model_verified_ids':[s['id'] for s in valid],
                    'types':counts,'test_required':required,'test_shortage':max(0,required-len(valid)) if required is not None else None,'quotas':quotas,'test_requirement_status':model_demand,
                    'actual_valid_capacity':None,'basement_area_m2':envelope.area,'perimeter_m':envelope.length,
                    'ramp_centerline_length_m':sum(LineString([p[:2] for p in r.centerline]).length for r in [entry,exit]) if floor_access is None else 0,'excavation_volume_m3':None},
          'structure':ctx['structure'],'display':{'envelope':mapping(envelope),'aisles':[{'id':a.id,'geometry':mapping(g),'direction':a.direction} for a,g in aisles.values()],
                      'walkway':mapping(walkway),'cores':ctx['cores'],'reservations':reservations,'accesses':{k:mapping(g) for k,g in accesses.items()},'chargers':{k:mapping(g) for k,g in chargers.items()}},
          'actual_site_verified':False,'structural_safety_status':'NOT_EVALUATED','statutory_status':'UNKNOWN',
          'unknown_reasons':['실제 대지·법규·도면·정수정책 미검수','지반·구조 안전·전이 필요성 미검수','P09 층간 램프·수직 코어·다층 통합 미검수'],
          'scope':'명시한 시험 차량/상수 곡률·직선 램프·직교 북향 주차열 모델. 속도·타이어·경사 전이 하부 접촉·동적 회피·실제 도로 접속·소방 상세 미검수.'})
