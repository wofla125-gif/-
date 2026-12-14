"""Compose a connection proposal from a saved parking plan. Never invent a road.

Candidates, ramps, floor geometry and fixed ground are preserved. Slab openings
and vertical reservations are design proposals; P09 alone counts connected bays.
"""
import copy
import math
from pydantic import Field
from shapely.geometry import box,mapping,shape
from shapely.ops import unary_union
from .models import StrictInput
from .building_library import ID
from .geometry import GeometryError,canonical_hash
from .multilevel_models import IntegrationInput
from .parking_models import ParkingContextInput,Candidate
from .parking import context_result,evaluate_parking
from .store import ConflictError

VERSION='saved-single-level-connection-1'

class AutoIntegrationInput(StrictInput):
    expected_revision:int=Field(ge=1)
    parking_plan_id:ID
    parking_plan_sha256:str=Field(pattern=r'^[a-f0-9]{64}$')
    bottom_slab_thickness_m:float=Field(gt=0,le=3,allow_inf_nan=False)

def error(code,reason):raise GeometryError(code,reason,409)

def ramp_opening(nodes,width,vehicle,z0,z1,envelope):
    """Propose z-relevant conservative openings, not a structural design."""
    pieces=[]
    for a,b in zip(nodes,nodes[1:]):
        dx=b[0]-a[0];dz=b[2]-a[2]
        if dx<=0 or abs(b[1]-a[1])>1e-7:error('AUTO_INTEGRATION_RAMP','현재 연결 생성은 기존 동향 직선 램프만 지원합니다. 램프를 임의 이동하지 않았습니다.')
        slope=abs(dz/dx);pitch=max(vehicle.rear_overhang_m,vehicle.wheelbase_m+vehicle.front_overhang_m)*slope
        pad=(vehicle.height_m+vehicle.clearance_m)*slope
        lower=z0-vehicle.height_m-vehicle.clearance_m-pitch;upper=z1+pitch
        lo,hi=0.,1.
        if abs(dz)<1e-9:
            if not lower<a[2]<upper:continue
        else:
            times=[(lower-a[2])/dz,(upper-a[2])/dz];lo=max(0.,min(times));hi=min(1.,max(times))
        if lo>=hi:continue
        half=max(width/2,vehicle.width_m/2+vehicle.clearance_m)
        pieces.append(box(a[0]+dx*lo-vehicle.rear_overhang_m-vehicle.clearance_m-pad-.01,a[1]-half,
                          a[0]+dx*hi+vehicle.wheelbase_m+vehicle.front_overhang_m+vehicle.clearance_m+pad+.01,a[1]+half))
    result=unary_union(pieces).intersection(envelope)
    return mapping(result) if not result.is_empty else None

def compose(project,context,selection,plan,thickness):
    c=ParkingContextInput(expected_revision=project['revision'],**context['input'])
    checked=context_result(c,selection)
    if checked['missing']:error('AUTO_INTEGRATION_NEEDS_INPUT',' / '.join(checked['missing']))
    bottom=c.floor_z_m-thickness
    if c.ground_z_m-bottom>c.maximum_depth_m+1e-7:error('AUTO_INTEGRATION_DEPTH','바닥 슬래브까지 포함하면 저장된 최대 깊이를 초과합니다. 두께 또는 지하 깊이 조건을 검토하세요.')
    if c.ceiling_z_m>=c.ground_z_m:error('AUTO_INTEGRATION_SLAB','저장된 지상 높이와 지하 천장 사이에 상부 슬래브 두께가 없습니다.')
    ramp_in=next(r for r in c.ramps if r.role=='ENTRY');ramp_out=next(r for r in c.ramps if r.role=='EXIT')
    entry=ramp_in.centerline[-1][:2];exit=ramp_out.centerline[0][:2]
    if abs(entry[1]-exit[1])>1e-7 or exit[0]<=entry[0]:error('AUTO_INTEGRATION_PORTALS','기존 진입·진출의 동향 직선 층 통과 경로를 구성할 수 없습니다.')
    level={'id':'B1','envelope':c.envelope,'floor_z_m':c.floor_z_m,'ceiling_z_m':c.ceiling_z_m,
        'structure':c.structure.model_dump(mode='json'),'aisles':[a.model_dump(mode='json') for a in c.aisles],
        'walkway_geometry':c.walkway_geometry,'core_connections':[x.model_dump(mode='json') for x in c.core_connections],
        'entry_point':entry,'exit_point':exit,'transit':{'start':[*entry,0.],'segments':[{'length_m':exit[0]-entry[0],'gear':'FWD'}]},
        'candidate':copy.deepcopy(plan['evaluation']['candidate'])}
    used={s['id'] for s in level['candidate']['stalls']}|{a.id for a in c.aisles}|{r['id'] for r in checked['structure']['reservations']}
    def ident(kind,index):
        base=f'auto_{kind}_{index}';value=base;n=0
        while value in used:n+=1;value=f'{base}_{n}'
        used.add(value);return value
    ramps=[{'id':ident('ramp',i),'from_level':'GROUND' if r.role=='ENTRY' else 'B1','to_level':'B1' if r.role=='ENTRY' else 'GROUND',
        'width_m':r.width_m,'centerline':r.model_dump(mode='json')['centerline']} for i,r in enumerate([ramp_in,ramp_out])]
    shafts=[{'id':ident('shaft',i),'building_id':core['building_id'],'core_id':core['id'],'geometry':core['geometry'],
        'z_bottom_m':bottom,'z_top_m':c.ground_z_m,'landings':[{'level_id':lid,'point':[*core['entrance'],z]} for lid,z in [('GROUND',c.ground_z_m),('B1',c.floor_z_m)]],
        'basis':'GENERATED_PLANNING_PROPOSAL' if c.data_class=='REAL' else 'SYNTHETIC_ASSUMPTION',
        'unknown_reason':'고정 코어 투영의 예약 공간 제안. 실제 계단·승강기·피난·구조 설계 미검수'} for i,core in enumerate(checked['cores'])]
    slabs=[];envelope=shape(c.envelope)
    for lid,z0,z1 in [('GROUND',c.ceiling_z_m,c.ground_z_m),('B1',bottom,c.floor_z_m)]:
        openings=[]
        for i,r in enumerate(ramps):
            g=ramp_opening(r['centerline'],r['width_m'],c.vehicle,z0,z1,envelope)
            if g:openings.append({'id':ident('opening',len(used)),'kind':'RAMP','reference_id':r['id'],'geometry':g})
        openings.extend({'id':ident('opening',len(used)),'kind':'CORE','reference_id':shaft['id'],'geometry':shaft['geometry']} for shaft in shafts)
        slabs.append({'id':ident('slab',len(slabs)),'level_id':lid,'geometry':c.envelope,'z_bottom_m':z0,'z_top_m':z1,'openings':openings})
    return IntegrationInput(expected_revision=project['revision'],name='저장 주차안의 단층 연결 기획',data_class=c.data_class,
        base_context_id=context['id'],base_context_sha256=context['sha256'],source=c.source,
        maximum_levels=1,maximum_excavation_depth_m=c.maximum_depth_m,levels=[level],ramps=ramps,slabs=slabs,core_shafts=shafts,
        change_reason=f"{VERSION}: 주차안 {plan['id']} / {plan['sha256']}. 바닥 두께 {thickness}m은 입력 기획값. 개구·수직 예약 제안, 실제 구조/피난 미검수.")

def preview(store,pid,data):
    p=store.get(pid)
    if p['revision']!=data.expected_revision:raise ConflictError()
    record=store.parking_plan(pid,data.parking_plan_id);plan=record['plan']
    if plan['sha256']!=data.parking_plan_sha256 or not record['is_current']:error('AUTO_INTEGRATION_STALE','현재 고정 지상에 연결된 저장 주차안을 선택하세요.')
    context,selection=store._context(pid,plan['context']['id'],plan['context']['sha256'])
    fresh=evaluate_parking(context,Candidate(**plan['evaluation']['candidate']),selection)
    if canonical_hash(fresh)!=plan['evaluation_sha256']:error('AUTO_INTEGRATION_REPRODUCTION','저장 주차안을 현재 입력에서 재현하지 못했습니다.')
    raw=compose(p,context,selection,plan,data.bottom_slab_thickness_m)
    evaluation=store.preview_integration(pid,raw)
    if store.get(pid)['revision']!=data.expected_revision:raise ConflictError()
    return {'input':raw.model_dump(mode='json'),'evaluation':evaluation,'automatic_generation':{
        'version':VERSION,'source_plan':{k:plan[k] for k in ('id','version','sha256')},'ground_changed':False,'parking_candidate_changed':False,
        'bottom_slab_thickness_m':data.bottom_slab_thickness_m,'structural_safety_status':'NOT_EVALUATED',
        'scope':'저장된 단층 주차안·램프 유지, 슬래브 개구·고정 코어 수직 예약·직선 통과 경로 기획 제안. 지하 전체/다층 자동 설계 아님'}}
