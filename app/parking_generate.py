"""Own finite orthogonal-row generator. Its output has no validity/count authority."""
import math
from shapely.geometry import box,mapping
from .geometry import GeometryError,canonical_hash
from .parking_models import ParkingContextInput,Candidate,GenerateInput

POLICY={'version':'orthogonal-parking-3','angle_deg':90,'row_heading':'north','maximum_candidate_stalls':60,
        'core_choice':'lowest_entrance_xy_then_geometry_not_record_order'}

def generate(context,data:GenerateInput,*,portals=None):
    c=ParkingContextInput(expected_revision=1,**context['input'])
    if context['missing']:raise GeometryError('PARKING_NEEDS_INPUT','지하 입력의 미정 항목부터 보완하세요.',409)
    entry_point=portals.entry_xy if portals else next(r for r in c.ramps if r.role=='ENTRY').centerline[-1]
    exit_point=portals.exit_xy if portals else next(r for r in c.ramps if r.role=='EXIT').centerline[0]
    cores=context['cores'];stalls=[]
    if not cores:raise GeometryError('CORE_REFERENCE','선택 지상의 코어가 필요합니다.')
    # Normalized building IDs depend on template UUID ordering. A storage ID or
    # array order must not change the physical walking route and counted supply.
    # This bounded generator still proposes one route, independently checked below.
    core=min(cores,key=lambda core:(tuple(core['entrance']),canonical_hash(core['geometry']),core['building_id'],core['id']))
    door=core['entrance'];v=c.vehicle
    ev_rule=next((r for r in c.real_policy.spaces if r.kind=='EV'),None) if c.real_policy else None
    for row in data.rows:
        if len(set(row.accessible_indices))!=len(row.accessible_indices) or len(set(row.ev_indices))!=len(row.ev_indices) or any(i<0 or i>=row.count for i in row.accessible_indices+row.ev_indices):raise GeometryError('ROW_TYPES','구획 종류 인덱스·중복을 확인하세요.')
        for i in range(row.count):
            x=row.x_start_m+i*row.pitch_m;y=row.front_y_m;X=x+row.width_m;Y=y+row.depth_m
            center=(x+X)/2;parked_y=y+v.rear_overhang_m+row.rear_margin_m
            turn_x=center-row.turn_radius_m;lane_y=parked_y-row.straight_approach_m-row.turn_radius_m
            if abs(lane_y-entry_point[1])>1e-6 or abs(lane_y-exit_point[1])>1e-6 or turn_x<=entry_point[0] or turn_x>=exit_point[0]:
                raise GeometryError('GENERATOR_DOMAIN','초기 생성기는 동향 직선 차로·분리 램프에 접속하는 북향 직교열만 지원합니다.')
            arc={'length_m':math.pi*row.turn_radius_m/2,'curvature_per_m':1/row.turn_radius_m,'gear':'FWD'}
            approach={'length_m':row.straight_approach_m,'curvature_per_m':0,'gear':'FWD'}
            kinds=['GENERAL']
            if i in row.accessible_indices:kinds.append('ACCESSIBLE')
            if i in row.ev_indices:kinds.append('EV')
            access=mapping(box(X,y,X+row.access_width_m,max(Y,row.walk_y_m+.5)))
            ev_gap=min(.1,ev_rule.equipment_reach_m/2) if ev_rule else .1
            charger=(mapping(box(x+.2,Y+ev_gap,x+.2+ev_rule.equipment_width_m,Y+ev_gap+ev_rule.equipment_depth_m))
                     if ev_rule else mapping(box(x+.2,Y+.1,x+.8,Y+.7))) if 'EV' in kinds else None
            stalls.append({'id':f'{row.id}_s{i+1}','geometry':mapping(box(x,y,X,Y)),'kinds':kinds,'aisle_id':row.aisle_id,
                           'access_geometry':access,'charger_geometry':charger,
                           'walk_path':[[X+row.access_width_m/2,y+row.depth_m/2],[X+row.access_width_m/2,row.walk_y_m],[door[0],row.walk_y_m],door],
                           'core_building_id':core['building_id'],'core_id':core['id'],
                           'entry':{'start':[entry_point[0],lane_y,0.],
                                    'segments':[{'length_m':turn_x-entry_point[0],'gear':'FWD'},arc,approach]},
                           'exit':{'start':[center,parked_y,math.pi/2],
                                   'segments':[{**approach,'gear':'REV'},{**arc,'gear':'REV'},
                                               {'length_m':exit_point[0]-turn_x,'gear':'FWD'}]}})
    return Candidate(name=('실제 기획 조건부 직교열 후보' if c.data_class=='REAL' else 'SYNTHETIC_TEST 직교열 후보'),generator=POLICY['version'],stalls=stalls,row_inputs=data.rows)
