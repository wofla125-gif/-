"""P09 flat-floor reinspection + 3D reserved volumes + directed ground connection proof."""
import copy
import math
from shapely.geometry import box,Point,mapping,LineString,shape
from shapely.ops import unary_union
from .parking import dimensional_policy,context_result,evaluate_parking,FloorAccess,plain,intersects,EPS,requirement_status
from .parking_models import ParkingContextInput,GenerateInput
from .parking_generate import generate
from .parking_motion import trace
from .geometry import _geometry,GeometryError,canonical_hash

POLICY={'version':'parking-integration-5','max_registered_levels':4,'max_total_stalls':120,
        'maximum_levels_and_depth_required':True,'ground_layout_mutable':False,
        'actual_valid_capacity_enabled':False,'ramp_scope':'directed_straight_east_xy_piecewise_z',
        'ramp_landing_scope':'explicit_flat_end_segments_at_least_vehicle_length_plus_clearances',
        'ramp_overlap_scope':'conservative_disjoint_volume_bands_no_shared_or_crossing_ramps',
        'vertical_core_scope':'fixed_footprint_reserved_shaft_and_landings_not_detailed_stair_design'}

def fail(code,text):raise GeometryError(code,text,409)

def level_context(base,level,data,selection):
    raw=copy.deepcopy(base['input'])
    raw.update(name=data.name+' / '+level.id,source=data.source.model_dump(mode='json'),maximum_depth_m=data.maximum_excavation_depth_m,
               envelope=level.envelope,floor_z_m=level.floor_z_m,ceiling_z_m=level.ceiling_z_m,
               structure=level.structure.model_dump(mode='json'),aisles=[a.model_dump(mode='json') for a in level.aisles],
               walkway_geometry=level.walkway_geometry,core_connections=[c.model_dump(mode='json') for c in level.core_connections],ramps=[])
    ctx=context_result(ParkingContextInput(expected_revision=1,**raw),selection,integrated=True)
    if ctx['missing']:fail('INTEGRATION_NEEDS_INPUT',' / '.join(ctx['missing']))
    for r in ctx['structure']['reservations']:
        r['id']=level.id+'__'+r['id']
    return ctx

def pose_end_ok(trace_result,point):
    return math.dist(trace_result['end'][:2],point)<=EPS and abs(math.remainder(trace_result['end'][2],2*math.pi))<=EPS

def evaluate_integration(data,base,selection):
    if data.data_class!=selection['data_class'] or data.source.data_class!=data.data_class:fail('INTEGRATION_CLASS','지상 선택·지하 통합 자료 구분이 다릅니다.')
    allowed={'SYNTHETIC_ASSUMPTION'} if data.data_class=='SYNTHETIC_TEST' else {'OWNER_REVIEWED_PLANNING','GENERATED_PLANNING_PROPOSAL'}
    if any(s.basis not in allowed for s in data.core_shafts):fail('CORE_SHAFT_CLASS','수직 코어의 실제 기획/시험 자료 구분이 다릅니다.')
    if data.maximum_levels is None or data.maximum_excavation_depth_m is None:fail('INTEGRATION_NEEDS_INPUT','지하층수와 최대 굴착 깊이의 유한 범위를 먼저 명시하세요.')
    if len(data.levels)>data.maximum_levels:fail('BASEMENT_LEVEL_LIMIT','명시한 지하층수 한도를 초과했습니다.')
    levels={f.id:f for f in data.levels}
    if len(levels)!=len(data.levels) or 'GROUND' in levels:fail('LEVEL_ID','층 ID가 중복되거나 GROUND와 겹칩니다.')
    ground=base['input']['ground_z_m'];vehicle=ParkingContextInput(expected_revision=1,**base['input']).vehicle
    assumptions=dimensional_policy(ParkingContextInput(expected_revision=1,**base['input']))
    if vehicle is None or assumptions is None or ground is None:fail('INTEGRATION_NEEDS_INPUT','기준 지하 입력의 차량·시험 규칙·지상 레벨이 미정입니다.')
    if not selection['scene']['floors'] or abs(min(f['z_bottom_m'] for f in selection['scene']['floors'])-ground)>EPS:fail('GROUND_DATUM','지상 접속 기준고가 고정 지상 최저층 바닥과 다릅니다. 다른 도로 접속 기준고는 현재 미지원입니다.')
    if len({f.floor_z_m for f in data.levels})!=len(data.levels):fail('LEVEL_Z','서로 다른 층에는 서로 다른 기준고가 필요합니다.')
    for f in data.levels:
        if not 0<ground-f.floor_z_m<=data.maximum_excavation_depth_m:fail('BASEMENT_DEPTH_LIMIT','층 기준고가 명시한 깊이 한도를 초과했습니다.')
    budget=[0];geometries={}
    def geom(g):
        key=canonical_hash(g)
        if key not in geometries:geometries[key]=_geometry(plain(g),budget)[0]
        return geometries[key]
    checks=[]
    def check(rule,status,reason,objects=None):
        checks.append({'rule_id':rule,'status':status,'reason':reason,'object_ids':objects or []})
    contexts={f.id:level_context(base,f,data,selection) for f in data.levels}
    ownership=[];raw_candidates={}
    for f in data.levels:
        if f.candidate is None:
            if not f.rows:fail('LEVEL_CANDIDATE','각 층의 명시 후보 또는 생성 열을 준비하세요.')
            candidate=generate(contexts[f.id],GenerateInput(context_id=data.base_context_id,context_sha256=data.base_context_sha256,rows=f.rows),portals=FloorAccess(f.entry_point,f.exit_point))
        else:candidate=f.candidate
        raw_candidates[f.id]=candidate
        ownership += [(f.id,s.id) for s in candidate.stalls]+[(f.id,a.id) for a in f.aisles]+[(f.id,r['id']) for r in contexts[f.id]['structure']['reservations']]
    ids=[i for lid,i in ownership]
    if len(set(ids))!=len(ids):fail('CROSS_LEVEL_OBJECT_ID','구획·차로·구조 예약은 층마다 독립 고유 ID를 사용하세요.')
    if sum(len(c.stalls) for c in raw_candidates.values())>POLICY['max_total_stalls']:fail('INTEGRATION_RESOURCE_LIMIT','한 통합 요청의 구획 수 한도를 초과했습니다.')
    slabs={s.level_id:s for s in data.slabs}
    if len(slabs)!=len(data.slabs) or set(slabs)!=set(levels)|{'GROUND'}:fail('SLAB_LEVELS','지상과 각 층 바닥의 독립 슬래브를 하나씩 명시하세요.')
    all_ids=ids+[r.id for r in data.ramps]+[s.id for s in data.slabs]+[o.id for s in data.slabs for o in s.openings]+[c.id for c in data.core_shafts]
    if len(set(all_ids))!=len(all_ids):fail('INTEGRATION_OBJECT_ID','통합 객체 ID가 중복됩니다.')
    ramp_ids={r.id for r in data.ramps};shaft_ids={c.id for c in data.core_shafts}
    slab_geo={};slab_solids={};slab_ok={}
    for lid,s in slabs.items():
        z=ground if lid=='GROUND' else levels[lid].floor_z_m
        ok=abs(s.z_top_m-z)<=EPS and ground-data.maximum_excavation_depth_m<=s.z_bottom_m<s.z_top_m
        sg=geom(s.geometry);openings=[]
        if selection['scene']['site'] and not geom(selection['scene']['site']).covers(sg):fail('SLAB_SITE','슬래브가 고정 대지 밖입니다.')
        for o in s.openings:
            if o.reference_id not in (ramp_ids if o.kind=='RAMP' else shaft_ids):fail('OPENING_REFERENCE','슬래브 개구가 없는 연결 객체를 참조합니다.')
            og=geom(o.geometry)
            if not sg.covers(og):ok=False
            openings.append(og)
        if lid!='GROUND' and not sg.covers(geom(levels[lid].envelope)):ok=False
        slab_geo[lid]=sg;slab_solids[lid]=sg.difference(unary_union(openings));slab_ok[lid]=ok
        check('SLAB_LEVEL','PASS' if ok else 'FAIL','슬래브 바닥면 z·두께·깊이·개구·외곽 검사',[s.id])
    all_reservations=[]
    core_map={(c['building_id'],c['id']):c for c in contexts[data.levels[0].id]['cores']}
    for lid,ctx in contexts.items():
        for r in ctx['structure']['reservations']:
            if r['z_bottom_m']<ground-data.maximum_excavation_depth_m-EPS:fail('FOUNDATION_DEPTH_LIMIT','기초/예약 z도 명시한 깊이 안에 있어야 합니다.')
            all_reservations.append((r['id'],geom(r['geometry']),r['z_bottom_m'],r['z_top_m']))
    for frozen in selection['scene']['floors']:
        # Above-ground mass is frozen too. Piloti void is open only in this reserved model;
        # its core volumes remain solid, and actual piloti columns still require supplied structure.
        objects=[('core:'+c['id'],c['geometry']) for c in frozen['cores']]
        if frozen['kind']!='PILOTIS':objects.append(('solid_floor',frozen['geometry']))
        for oid,g in objects:
            all_reservations.append((f"fixed_ground:{frozen['building_id']}:{frozen['floor_no']}:{oid}",geom(g),frozen['z_bottom_m'],frozen['z_top_m']))
    floor_results={};transit_results={};ceiling_ok={}
    ordered=sorted(data.levels,key=lambda f:f.floor_z_m,reverse=True)
    for i,f in enumerate(ordered):
        above=slabs['GROUND' if i==0 else ordered[i-1].id]
        ceiling_ok[f.id]=abs(f.ceiling_z_m-above.z_bottom_m)<=EPS and slab_geo['GROUND' if i==0 else ordered[i-1].id].covers(geom(f.envelope))
        check('CEILING_SLAB','PASS' if ceiling_ok[f.id] else 'FAIL','입력 천장과 실제 상부 슬래브 하면·외곽 대조',[f.id,above.id])
        result=evaluate_parking(contexts[f.id],raw_candidates[f.id],selection,floor_access=FloorAccess(f.entry_point,f.exit_point))
        floor_results[f.id]=result
        if f.transit is None:
            transit_results[f.id]={'status':'UNKNOWN','reasons':['TRANSIT_PATH_MISSING']}
            check('FLOOR_TRANSIT','UNKNOWN','층 통과 경로 미제공. 그래프 간선으로 대체하지 않음',[f.id]);continue
        t=trace(f.transit,vehicle,[0]);errors=[]
        if math.dist(f.transit.start[:2],f.entry_point)>EPS or abs(math.remainder(f.transit.start[2],2*math.pi))>EPS or not pose_end_ok(t,f.exit_point):errors.append('TRANSIT_PORTAL_POSE')
        if not t['curvature_ok']:errors.append('TRANSIT_RADIUS')
        aisles=[(a,geom(a.geometry)) for a in f.aisles];support=unary_union([g for a,g in aisles]);blocked=unary_union([geom(s.geometry) for s in raw_candidates[f.id].stalls]+[geom(c['geometry']) for c in result['display']['cores']]+[geom(f.walkway_geometry)]+[g for rid,g,z0,z1 in all_reservations if z0<f.floor_z_m+max(vehicle.height_m+vehicle.clearance_m,assumptions.minimum_headroom_m) and z1>f.floor_z_m+EPS])
        if not support.covers(t['sweep']) or intersects(t['sweep'],blocked):errors.append('TRANSIT_SWEPT_ENVELOPE')
        for a,ag in aisles:
            used=any(ag.covers(Point(pose[:2])) for pose,gear in t['directions'])
            if used:
                coords=list(ag.minimum_rotated_rectangle.exterior.coords)
                if min(math.dist(coords[j],coords[j+1]) for j in range(4))+EPS<assumptions.minimum_aisle_width_m:errors.append('TRANSIT_AISLE_WIDTH:'+a.id)
            for pose,gear in t['directions']:
                if ag.covers(Point(pose[:2])) and (a.direction=='EAST' and gear*math.cos(pose[2])<-.001 or a.direction=='WEST' and gear*math.cos(pose[2])>.001):errors.append('TRANSIT_DIRECTION:'+a.id);break
        transit_results[f.id]={'status':'FAIL' if errors else 'PASS','reasons':errors,'sweep':mapping(t['sweep'])}
        check('FLOOR_TRANSIT',transit_results[f.id]['status'],','.join(errors) or '진입 포털에서 진출 포털까지 실제 차체 포락선 검사',[f.id])
    # Core shafts are explicit reserved volumes with landings and slab openings, never generated stairs.
    shaft_results=[];core_connected={lid:set() for lid in levels}
    for shaft in data.core_shafts:
        key=(shaft.building_id,shaft.core_id);core=core_map.get(key);errors=[];g=geom(shaft.geometry)
        if core is None or g.symmetric_difference(geom(core['geometry'])).area>EPS:errors.append('FIXED_CORE_FOOTPRINT')
        stops={s.level_id:s for s in shaft.landings}
        if len(stops)!=len(shaft.landings) or not set(stops)<=set(levels)|{'GROUND'} or 'GROUND' not in stops:errors.append('CORE_LANDINGS')
        if shaft.z_bottom_m>min(f.floor_z_m for f in data.levels) or shaft.z_top_m<ground:errors.append('CORE_VERTICAL_EXTENT')
        for lid,landing in stops.items():
            if lid not in levels and lid!='GROUND':continue
            z=ground if lid=='GROUND' else levels[lid].floor_z_m
            if abs(landing.point[2]-z)>EPS or core is None or math.dist(landing.point[:2],core.get('entrance') or (math.inf,math.inf))>EPS:errors.append('CORE_LANDING_POSE:'+lid)
            openings=[geom(o.geometry) for o in slabs[lid].openings if o.kind=='CORE' and o.reference_id==shaft.id]
            if not unary_union(openings).covers(g):errors.append('CORE_SLAB_OPENING:'+lid)
        for lid,slab in slabs.items():
            if slab.z_bottom_m<shaft.z_top_m and slab.z_top_m>shaft.z_bottom_m:
                openings=unary_union([geom(o.geometry) for o in slab.openings if o.kind=='CORE' and o.reference_id==shaft.id])
                if intersects(g,slab_geo[lid].difference(openings)):errors.append('CORE_PENETRATION:'+lid)
        if shaft.z_bottom_m<ground-data.maximum_excavation_depth_m or shaft.z_bottom_m>=shaft.z_top_m:errors.append('CORE_DEPTH')
        for rid,rg,z0,z1 in all_reservations:
            if z0<shaft.z_top_m and z1>shaft.z_bottom_m and intersects(g,rg):errors.append('CORE_RESERVATION:'+rid)
        status='FAIL' if errors else 'PASS'
        shaft_results.append({'id':shaft.id,'building_id':shaft.building_id,'core_id':shaft.core_id,'basis':shaft.basis,'status':status,'reasons':errors,'geometry':mapping(g),'z_bottom_m':shaft.z_bottom_m,'z_top_m':shaft.z_top_m,'landings':[s.model_dump(mode='json') for s in shaft.landings],'detailed_vertical_access_status':'UNKNOWN'})
        if status=='PASS':
            for lid in stops:
                if lid in levels:core_connected[lid].add(key)
        check('RESERVED_CORE_CONNECTION',status,','.join(errors) or '고정 코어 투영·예약 z·층별 출입점·슬래브 개구 연결. 계단/승강기 상세 안전 아님',[shaft.id])
    # Ramp centerlines are directed, eastbound; z-critical portions of their whole vehicle envelope are checked against slabs.
    ramp_results=[];edges=[];ramp_floor_conflicts={lid:[] for lid in levels}
    for ramp in data.ramps:
        errors=[];nodes=ramp.centerline
        if ramp.from_level==ramp.to_level or ramp.from_level not in set(levels)|{'GROUND'} or ramp.to_level not in set(levels)|{'GROUND'}:fail('RAMP_LEVEL_REFERENCE','연결 램프의 서로 다른 시작·도착 층을 확인하세요.')
        from_z=ground if ramp.from_level=='GROUND' else levels[ramp.from_level].floor_z_m
        to_z=ground if ramp.to_level=='GROUND' else levels[ramp.to_level].floor_z_m
        if abs(nodes[0][2]-from_z)>EPS or abs(nodes[-1][2]-to_z)>EPS:errors.append('RAMP_ENDPOINT_Z')
        if ramp.from_level!='GROUND' and math.dist(nodes[0][:2],levels[ramp.from_level].exit_point)>EPS:errors.append('RAMP_FROM_PORTAL')
        if ramp.to_level!='GROUND' and math.dist(nodes[-1][:2],levels[ramp.to_level].entry_point)>EPS:errors.append('RAMP_TO_PORTAL')
        deltas=[(b[0]-a[0],b[1]-a[1],b[2]-a[2]) for a,b in zip(nodes,nodes[1:])]
        if any(dx<=0 or abs(dy)>EPS for dx,dy,dz in deltas):errors.append('UNSUPPORTED_RAMP_XY')
        slopes=[dz/math.hypot(dx,dy) if math.hypot(dx,dy)>EPS else math.inf for dx,dy,dz in deltas]
        landing_length=vehicle.wheelbase_m+vehicle.front_overhang_m+vehicle.rear_overhang_m+2*vehicle.clearance_m
        if len(slopes)<3 or abs(slopes[0])>EPS or abs(slopes[-1])>EPS or deltas[0][0]<landing_length or deltas[-1][0]<landing_length:errors.append('RAMP_FLAT_LANDING')
        if any(not min(from_z,to_z)-EPS<=p[2]<=max(from_z,to_z)+EPS for p in nodes):errors.append('RAMP_INTERMEDIATE_Z')
        if any(abs(s)>assumptions.maximum_ramp_slope+EPS for s in slopes):errors.append('RAMP_SLOPE')
        if any(abs(b-a)>assumptions.maximum_grade_break+EPS for a,b in zip([0]+slopes,slopes+[0])):errors.append('RAMP_GRADE_TRANSITION')
        if ramp.width_m<max(assumptions.minimum_aisle_width_m,vehicle.width_m+2*vehicle.clearance_m):errors.append('RAMP_WIDTH')
        projection=LineString([n[:2] for n in nodes]).buffer(ramp.width_m/2,cap_style='square')
        relevant=[f for f in data.levels if min(from_z,to_z)-EPS<=f.floor_z_m<=max(from_z,to_z)+EPS]
        if any(not geom(f.envelope).covers(projection) for f in relevant):errors.append('RAMP_ENVELOPE')
        for segment_index,(a,b) in enumerate(zip(nodes,nodes[1:])):
            if b[0]<=a[0] or abs(b[1]-a[1])>EPS:continue
            pitch=max(vehicle.rear_overhang_m,vehicle.wheelbase_m+vehicle.front_overhang_m)*abs(slopes[segment_index])
            vehicle_top=vehicle.height_m+vehicle.clearance_m+pitch;vehicle_bottom=pitch
            longitudinal_pitch_pad=(vehicle.height_m+vehicle.clearance_m)*abs(slopes[segment_index])
            # Every XY part where a conservative pitched body can overlap a z volume.
            def portion(z0,z1):
                lo,hi=0.,1.;dz=b[2]-a[2]
                lower=z0-vehicle_top;upper=z1+vehicle_bottom
                if abs(dz)<EPS:
                    if not lower<a[2]<upper:return None
                else:
                    t0=(lower-a[2])/dz;t1=(upper-a[2])/dz;lo=max(lo,min(t0,t1));hi=min(hi,max(t0,t1))
                if lo>=hi:return None
                x0=a[0]+(b[0]-a[0])*lo;x1=a[0]+(b[0]-a[0])*hi
                return box(x0-vehicle.rear_overhang_m-vehicle.clearance_m-longitudinal_pitch_pad,a[1]-vehicle.width_m/2-vehicle.clearance_m,x1+vehicle.wheelbase_m+vehicle.front_overhang_m+vehicle.clearance_m+longitudinal_pitch_pad,a[1]+vehicle.width_m/2+vehicle.clearance_m)
            for lid,slab in slabs.items():
                p=portion(slab.z_bottom_m,slab.z_top_m)
                # Only openings explicitly assigned to this ramp can certify its passage.
                openings=unary_union([geom(o.geometry) for o in slab.openings if o.kind=='RAMP' and o.reference_id==ramp.id])
                if p is not None and intersects(p,slab_geo[lid].difference(openings)):errors.append('RAMP_SLAB_COLLISION:'+slab.id)
            for rid,g,z0,z1 in all_reservations:
                p=portion(z0,z1)
                if p is not None and intersects(p,g):errors.append('RAMP_RESERVATION_COLLISION:'+rid)
            for c in shaft_results:
                p=portion(c['z_bottom_m'],c['z_top_m'])
                if p is not None and intersects(p,geom(c['geometry'])):errors.append('RAMP_CORE_COLLISION:'+c['id'])
            for lid,f in levels.items():
                # Flat landings at this floor are the same continuous driving surface.
                if abs(a[2]-f.floor_z_m)<=EPS and abs(b[2]-f.floor_z_m)<=EPS and lid in [ramp.from_level,ramp.to_level]:continue
                p=portion(f.floor_z_m,f.floor_z_m+max(vehicle.height_m+vehicle.clearance_m,assumptions.minimum_headroom_m))
                if p is not None:ramp_floor_conflicts[lid].append((ramp.id,p))
        status='FAIL' if errors else 'PASS';ramp_results.append({'id':ramp.id,'from_level':ramp.from_level,'to_level':ramp.to_level,'status':status,'reasons':sorted(set(errors)),'geometry':mapping(projection),'centerline':nodes,'slopes':[s if math.isfinite(s) else None for s in slopes]})
        check('RAMP_3D_CONNECTION',status,','.join(sorted(set(errors))) or '층 포털·방향·폭·경사·전이·차체 z와 슬래브/구조/코어 검사',[ramp.id])
        if status=='PASS':edges.append(('GROUND_IN' if ramp.from_level=='GROUND' else ramp.from_level+'_OUT','GROUND_OUT' if ramp.to_level=='GROUND' else ramp.to_level+'_IN',ramp.id))
    for i,a in enumerate(ramp_results):
        for b in ramp_results[i+1:]:
            az=[p[2] for p in a['centerline']];bz=[p[2] for p in b['centerline']]
            if max(min(az),min(bz))<min(max(az)+vehicle.height_m+vehicle.clearance_m,max(bz)+vehicle.height_m+vehicle.clearance_m) and intersects(shape(a['geometry']),shape(b['geometry'])):
                for r,other in [(a,b),(b,a)]:
                    r['status']='FAIL';r['reasons'].append('RAMP_VOLUME_OVERLAP:'+other['id'])
                check('RAMP_VOLUME_SEPARATION','FAIL','분리 램프의 보수적 z/XY 예약 영역 중첩. 교차/공유 램프는 현재 미지원',[a['id'],b['id']])
    edges=[e for e in edges if next(r for r in ramp_results if r['id']==e[2])['status']=='PASS']
    for lid,t in transit_results.items():
        if t.get('sweep'):
            f=levels[lid];g=shape(t['sweep']);reasons=[]
            if not slab_solids[lid].covers(g):reasons.append('TRANSIT_FLOOR_OPENING')
            for rid,rg in ramp_floor_conflicts[lid]:
                if intersects(g,rg):reasons.append('TRANSIT_RAMP_VOLUME:'+rid)
            for sid,slab in slabs.items():
                if sid!=lid and slab.z_bottom_m<f.floor_z_m+vehicle.height_m+vehicle.clearance_m and slab.z_top_m>f.floor_z_m+EPS and intersects(g,slab_solids[sid]):reasons.append('TRANSIT_SLAB_COLLISION:'+slab.id)
            if reasons:
                t['status']='FAIL';t['reasons']+=reasons
                check('TRANSIT_SLAB','FAIL',','.join(reasons),[lid])
        if t['status']=='PASS' and slab_ok[lid] and ceiling_ok[lid]:edges.append((lid+'_IN',lid+'_OUT','transit:'+lid))
    def reachable(start,end):
        frontier=[start];visited=set()
        while frontier:
            n=frontier.pop()
            if n==end:return True
            if n in visited:continue
            visited.add(n);frontier.extend(b for a,b,i in edges if a==n)
        return False
    counted=[];per_floor=[]
    for f in data.levels:
        r=floor_results[f.id];entry_ok=reachable('GROUND_IN',f.id+'_IN');exit_ok=reachable(f.id+'_OUT','GROUND_OUT')
        local=[];connected=[]
        for stall in r['stalls']:
            reasons=[];bay=geom(stall['geometry'])
            if not slab_ok[f.id] or not slab_solids[f.id].covers(bay):reasons.append('FLOOR_SLAB_SUPPORT')
            for m in stall['motion']:
                mg=shape(m['sweep'])
                if not slab_solids[f.id].covers(mg):reasons.append('MOTION_FLOOR_OPENING')
                for sid,slab in slabs.items():
                    if sid!=f.id and slab.z_bottom_m<f.floor_z_m+vehicle.height_m+vehicle.clearance_m and slab.z_top_m>f.floor_z_m+EPS and intersects(mg,slab_solids[sid]):reasons.append('MOTION_SLAB_COLLISION:'+slab.id)
            source_stall=next(s for s in raw_candidates[f.id].stalls if s.id==stall['id'])
            specials=[geom(g) for g in [source_stall.access_geometry,source_stall.charger_geometry] if g]
            for g in specials:
                if not slab_solids[f.id].covers(g):reasons.append('SPECIAL_FLOOR_OPENING')
            pedestrian=LineString(source_stall.walk_path).buffer(assumptions.minimum_walkway_width_m/2,cap_style='flat') if source_stall.walk_path else None
            if pedestrian is not None:
                core_support=unary_union([geom(c['geometry']) for c in r['display']['cores']])
                if not unary_union([slab_solids[f.id],core_support]).covers(pedestrian):reasons.append('WALK_FLOOR_OPENING')
            for rid,rg in ramp_floor_conflicts[f.id]:
                if intersects(bay,rg) or any(intersects(sg,rg) for sg in specials) or pedestrian is not None and intersects(pedestrian,rg) or any(intersects(shape(m['sweep']),rg) for m in stall['motion']):reasons.append('RAMP_VOLUME:'+rid)
            if not ceiling_ok[f.id]:reasons.append('CEILING_SLAB')
            for rid,g,z0,z1 in all_reservations:
                if z0<f.floor_z_m+max(vehicle.height_m+vehicle.clearance_m,assumptions.minimum_headroom_m) and z1>f.floor_z_m+EPS and intersects(bay,g):reasons.append('CROSS_LEVEL_RESERVATION:'+rid)
                if pedestrian is not None and z0<f.floor_z_m+assumptions.minimum_headroom_m and z1>f.floor_z_m+EPS and intersects(pedestrian,g):reasons.append('CROSS_LEVEL_WALK:'+rid)
                if z0<f.floor_z_m+assumptions.minimum_headroom_m and z1>f.floor_z_m+EPS and any(intersects(sg,g) for sg in specials):reasons.append('CROSS_LEVEL_SPECIAL:'+rid)
                for m in stall['motion']:
                    if z0<f.floor_z_m+vehicle.height_m+vehicle.clearance_m and z1>f.floor_z_m+EPS and intersects(shape(m['sweep']),g):reasons.append('CROSS_LEVEL_MOTION:'+rid)
            key=(source_stall.core_building_id,source_stall.core_id)
            if key not in core_connected[f.id]:reasons.append('VERTICAL_CORE_NOT_CONNECTED')
            if not entry_ok:reasons.append('GROUND_ENTRY_UNREACHABLE')
            if not exit_ok:reasons.append('GROUND_EXIT_UNREACHABLE')
            stall['integration_reasons']=sorted(set(reasons));stall['integration_status']='PASS' if stall['status']=='PASS' and not reasons else 'UNKNOWN' if stall['status']=='UNKNOWN' and not reasons else 'FAIL'
            if stall['status']=='PASS':local.append(stall['id'])
            if stall['integration_status']=='PASS':connected.append(stall['id']);counted.append(stall)
        per_floor.append({'id':f.id,'floor_z_m':f.floor_z_m,'ceiling_z_m':f.ceiling_z_m,'local_model_verified_count':len(local),'connected_model_verified_count':len(connected),'connected_ids':connected,'ground_entry_reachable':entry_ok,'ground_exit_reachable':exit_ok,'evaluation':r,'transit':transit_results[f.id],'structure':contexts[f.id]['structure']})
        check('GROUND_REACHABILITY','PASS' if entry_ok and exit_ok else 'FAIL','실제 검사한 층 통과 경로와 방향성 램프로 지상 진입·진출을 각각 탐색',[f.id])
    # Structural alignment is a warning/UNKNOWN, never an automatic movement or safety certification.
    structure_mismatches=[]
    for upper,lower in zip(ordered,ordered[1:]):
        ug=unary_union([geom(r['geometry']) for r in contexts[upper.id]['structure']['reservations'] if r['kind'] in ['COLUMN','WALL']]);lg=unary_union([geom(r['geometry']) for r in contexts[lower.id]['structure']['reservations'] if r['kind'] in ['COLUMN','WALL']])
        if ug.symmetric_difference(lg).area>EPS:structure_mismatches.append({'upper_level':upper.id,'lower_level':lower.id,'status':'UNKNOWN','reason':'기둥/벽 예약 투영 불일치. 전이 필요성과 안전은 전문 검토 전'})
    demand=selection['evaluation']['ledger']['parking_demand'];required=demand.get('total_required') if demand else None
    quotas=[{'kind':q['kind'],'required':q['required'],'provided':sum(q['kind'] in s['kinds'] for s in counted) if q['kind'] in {'GENERAL','EV','ACCESSIBLE'} else None} for q in demand.get('quotas',[])] if demand else []
    for q in quotas:q['status']='UNKNOWN' if q['required'] is None or q['provided'] is None else 'PASS' if q['provided']>=q['required'] else 'FAIL'
    check('STRUCTURAL_SAFETY','UNKNOWN','구조/지반/하중 전달·계단/승강기 상세·실제 법규 미검수. 모델 검사로 안전 승인하지 않음')
    failed=[c for c in checks if c['status']=='FAIL'];feedback=[]
    requirement=requirement_status(required,len(counted),quotas)
    if failed or requirement!='PASS':
        feedback=[{'category':'UNDERGROUND_OPTIONS','message':'명시 깊이/층수 안에서 램프·개구·주차열·예약 조건을 조정해 새 버전을 검사하세요.'},
                  {'category':'GROUND_RESELECTION_PROPOSAL_ONLY','message':'필요하면 사용자가 다른 지상 후보를 명시 선택할 수 있습니다. 현재 지상 배치는 변경하지 않았습니다.'}]
    return plain({'policy':POLICY,'status':'FAIL' if failed or requirement=='FAIL' else 'CONDITIONAL','input':data.model_dump(mode='json',exclude={'expected_revision'}),
       'selected_layout':{k:selection[k] for k in ['id','version','sha256']},'base_context':{k:base[k] for k in ['id','version','sha256']},
       'levels':per_floor,'ramps':ramp_results,'slabs':[s.model_dump(mode='json') for s in data.slabs],'core_shafts':shaft_results,'checks':checks,
       'directed_edges':[{'from':a,'to':b,'object_id':i} for a,b,i in edges],
       'ledger':{'raw_stall_count':sum(len(c.stalls) for c in raw_candidates.values()),'local_model_verified_count':sum(f['local_model_verified_count'] for f in per_floor),
          'connected_model_verified_count':len(counted),'unique_connected_ids':[s['id'] for s in counted],'test_required':required,
          'test_shortage':max(0,required-len(counted)) if required is not None else None,'quotas':quotas,'test_requirement_status':requirement,
          'actual_valid_capacity':None,'registered_levels':len(data.levels),'deepest_floor_m':min(f.floor_z_m for f in data.levels),'excavation_volume_m3':None},
       'structural_mismatches':structure_mismatches,'structural_safety_status':'NOT_EVALUATED','actual_site_verified':False,'statutory_status':'UNKNOWN',
       'feedback':feedback,'unknown_reasons':['실제 대지·법규·도면·정수정책 미검수','코어 수직 예약/출입점 모델만 검사. 실제 계단/승강기/피난 상세 미검수','지반·내력·전이·차량 동역학/하부 종단 접촉 미검수'],
       'ground_layout_mutated':False,'optimality_claim':None})
