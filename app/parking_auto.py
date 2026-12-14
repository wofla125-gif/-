"""Propose orthogonal rows from a pinned, reviewed basement context, never road access.

No stall is counted here. The existing independent motion/connection evaluator
decides supply. Unsupported contexts return an explicit reason, not a fake plan.
"""
import math
from pydantic import Field
from shapely.geometry import shape,LineString
from .models import StrictInput
from .parking_models import ParkingContextInput,GenerateInput,Row
from .parking import dimensional_policy,context_result
from .geometry import GeometryError

class AutoParkingInput(StrictInput):
    context_id:str=Field(min_length=1,max_length=100)
    context_sha256:str=Field(pattern=r'^[a-f0-9]{64}$')
    variant:int=Field(default=0,ge=0,le=2)

def proposals(context,selection,variant=0):
    c=ParkingContextInput(expected_revision=1,**context['input'])
    checked=context_result(c,selection)
    if checked['missing']:raise GeometryError('PARKING_NEEDS_INPUT',' / '.join(checked['missing']),409)
    entry=next(r for r in c.ramps if r.role=='ENTRY').centerline[-1]
    exit=next(r for r in c.ramps if r.role=='EXIT').centerline[0]
    if abs(entry[1]-exit[1])>1e-7 or entry[0]>=exit[0]:
        raise GeometryError('AUTO_PARKING_DOMAIN','현재 자동열 생성은 동향 직선 차로의 분리 진입·진출 입력을 지원합니다. 도로 접속점을 임의 이동하지 않았습니다.',409)
    v=c.vehicle;policy=dimensional_policy(c);rules={s.kind:s for s in policy.spaces}
    if 'GENERAL' not in rules:raise GeometryError('AUTO_PARKING_GENERAL','일반 주차 구획 기준이 필요합니다.',409)
    width=max(s.width_m for s in policy.spaces)
    # Geometric search allowance for the evaluator's conservative swept bounds; not a legal dimension.
    allowance=.3
    margin=v.clearance_m+allowance
    depth=max(max(s.depth_m for s in policy.spaces),v.wheelbase_m+v.front_overhang_m+v.rear_overhang_m+2*margin+allowance)
    access=max(policy.minimum_walkway_width_m,max(s.access_width_m for s in policy.spaces))
    pitch=width+access+2*v.clearance_m+allowance
    radius=v.minimum_rear_axle_radius_m
    envelope=shape(c.envelope);walkway=shape(c.walkway_geometry)
    core=min(checked['cores'],key=lambda x:(tuple(x['entrance']),x['building_id'],x['id']))
    door=core['entrance']
    demand=selection['evaluation']['ledger'].get('parking_demand') or {}
    quotas={q['kind']:q['required'] for q in demand.get('quotas',[]) if q['required'] is not None}
    candidates=[]
    for aisle in sorted(c.aisles,key=lambda a:a.id):
        g=shape(aisle.geometry);x0,y0,x1,y1=g.bounds
        if not g.covers(LineString([entry[:2],exit[:2]])):continue
        front=y1;approach=front+v.rear_overhang_m+margin-entry[1]-radius
        if approach<=0:continue
        start=max(x0,envelope.bounds[0],entry[0]+radius+v.wheelbase_m+v.front_overhang_m)+variant*pitch/3
        end=min(x1,envelope.bounds[2],exit[0])
        count=min(30,math.floor((end-start-width-access)/pitch)+1)
        if count<1:continue
        # Candidate horizontal pedestrian corridors from actual walkway geometry.
        pieces=list(walkway.geoms) if hasattr(walkway,'geoms') else [walkway]
        edges=sorted(set(y for p in pieces for x,y in p.exterior.coords))
        ys=[(a+b)/2 for a,b in zip(edges,edges[1:])][:128]
        for walk_y in ys:
            if walk_y<front+depth+policy.minimum_walkway_width_m/2:continue
            fitting_count=0
            for n in range(count,0,-1):
                path=LineString([(start+width+access/2,walk_y),(start+(n-1)*pitch+width+access/2,walk_y),(door[0],walk_y)])
                if walkway.covers(path.buffer(policy.minimum_walkway_width_m/2,cap_style='flat')):
                    fitting_count=n;break
            if not fitting_count:continue
            row_count=fitting_count
            row=Row(id='auto_row',x_start_m=start,front_y_m=front,width_m=width,depth_m=depth,
                    pitch_m=pitch,count=row_count,aisle_id=aisle.id,turn_radius_m=radius,
                    straight_approach_m=approach,rear_margin_m=margin,walk_y_m=walk_y,
                    accessible_indices=list(range(min(row_count,quotas.get('ACCESSIBLE',0)))) if 'ACCESSIBLE' in rules else [],
                    ev_indices=list(range(min(row_count,quotas.get('EV',0)))) if 'EV' in rules else [],access_width_m=access)
            candidates.append(GenerateInput(context_id=context['id'],context_sha256=context['sha256'],rows=[row]))
            if len(candidates)==3:return candidates
    if candidates:return candidates
    raise GeometryError('AUTO_PARKING_NO_ROW','고정 차로·코어·보행 공간에 연결되는 자동 주차열을 찾지 못했습니다. 지하 입력을 보존했으며, 전체 배치 불가능을 뜻하지 않습니다.',409)

def propose(context,selection,variant=0):
    return proposals(context,selection,variant)[0]

def generate(store,pid,data):
    c,s=store._context(pid,data.context_id,data.context_sha256)
    requests=proposals(c,s,data.variant);evaluated=[];errors=[]
    for request in requests:
        try:evaluated.append(store.generate_parking(pid,request))
        except GeometryError as exc:errors.append({'code':exc.code,'reason':exc.message})
    if not evaluated:raise GeometryError('AUTO_PARKING_EVALUATION','제안된 주차열을 독립 검사하지 못했습니다. 기존 입력은 보존했습니다.',409)
    def rank(item):
        ev=item['evaluation'];ledger=ev['ledger']
        return (ev['status']!='FAIL',ledger['test_requirement_status']=='PASS',ledger['model_verified_stall_count'],-ledger['excluded_fail_count'])
    result=max(evaluated,key=rank)
    result['automatic_generation']={'version':'reviewed-context-rows-3','variant':data.variant,
        'variant_count':3,'evaluated_candidate_count':len(evaluated),'rejected_candidates':errors,'candidate_evaluations':[{'valid':r['evaluation']['ledger']['model_verified_stall_count'],'requirement_status':r['evaluation']['ledger']['test_requirement_status']} for r in evaluated],'selected_layout_sha256':s['sha256'],'ground_changed':False,
        'scope':'입력된 지하 외곽·차로·램프·보행·차량 기준 안의 단층 북향 직교열. 도로·지하 외곽 자동 설계와 전역 최적은 아님.'}
    return result
