"""Fill missing circulation geometry inside a supplied basement and pinned portals.

This is a bounded design proposal. It never infers roads, policies or structure,
overwrites authored circulation, or counts bays without the independent evaluator.
"""
import copy
import math
from pydantic import Field
from shapely.geometry import box,LineString,mapping,shape
from shapely.ops import unary_union
from .models import StrictInput
from .building_library import ID
from .parking_models import ParkingContextInput
from .parking import context_result,dimensional_policy,evaluate_parking
from .parking_generate import generate
from .parking_auto import proposals
from .geometry import GeometryError,canonical_hash
from .store import ConflictError

VERSION='missing-circulation-proposal-1'

class CirculationInput(StrictInput):
    expected_revision:int=Field(ge=1)
    context_id:ID
    context_sha256:str=Field(pattern=r'^[a-f0-9]{64}$')

def fail(code,text):raise GeometryError(code,text,409)

def prepare(context,selection,revision):
    c=ParkingContextInput(expected_revision=revision,**context['input'])
    checked=context_result(c,selection)
    generated=[]
    if not c.aisles:generated.append('aisles')
    if c.walkway_geometry is None:generated.append('walkway_geometry')
    existing={(x.building_id,x.core_id) for x in c.core_connections or []}
    absent=[x for x in checked['cores'] if (x['building_id'],x['id']) not in existing]
    if absent:generated.append('core_connections')
    if not generated:fail('CIRCULATION_ALREADY_DEFINED','차로·보행·코어 연결이 이미 있습니다. 기존 형상을 덮어쓰지 않았습니다.')
    allowed={'차로 미정','walkway_geometry 미정','core_connections 미정','모든 고정 코어의 지하 연결 가정 필요'}
    missing=[x for x in checked['missing'] if x not in allowed]
    if missing:fail('CIRCULATION_PREREQUISITES','먼저 지하 외곽·출입·기준을 준비하세요: '+' / '.join(missing))
    if not checked['cores'] or any(x.get('entrance') is None for x in checked['cores']):fail('CIRCULATION_CORE','고정 주동의 코어 출입점이 필요합니다.')
    entry=next(r for r in c.ramps if r.role=='ENTRY').centerline[-1]
    exit=next(r for r in c.ramps if r.role=='EXIT').centerline[0]
    if abs(entry[1]-exit[1])>1e-7 or entry[0]>=exit[0]:fail('CIRCULATION_DOMAIN','현재 자동 구성은 같은 동향 직선 차로에 접속하는 저장 출입점만 지원합니다. 도로·램프를 이동하지 않았습니다.')
    v=c.vehicle;policy=dimensional_policy(c);envelope=shape(c.envelope)
    half=max(policy.minimum_walkway_width_m/2,.01)
    # Envelope of the supported north-turn model; exact motion is checked later.
    front=entry[1]+v.minimum_rear_axle_radius_m+math.hypot(v.wheelbase_m+v.front_overhang_m,v.width_m/2)+v.width_m+2*v.clearance_m+.3
    depth=max(max(r.depth_m for r in policy.spaces),v.wheelbase_m+v.front_overhang_m+v.rear_overhang_m+2*(v.clearance_m+.3)+.3)
    charger=max((r.equipment_depth_m+min(.1,r.equipment_reach_m/2) for r in policy.spaces if r.kind=='EV'),default=0.)
    if c.aisles:front=max(shape(a.geometry).bounds[3] for a in c.aisles)
    raw=c.model_dump(mode='json',exclude={'expected_revision'});variants=[];rejected=[]
    for index in range(3 if 'walkway_geometry' in generated else 1):
        proposal=copy.deepcopy(raw)
        if 'aisles' in generated:
            lower=min(entry[1]+v.minimum_rear_axle_radius_m-math.hypot(v.minimum_rear_axle_radius_m+v.width_m/2+v.clearance_m,v.rear_overhang_m+v.clearance_m)-.3,front-policy.minimum_aisle_width_m)
            aisle=box(entry[0]-v.rear_overhang_m-v.clearance_m-.3,lower,exit[0]+v.wheelbase_m+v.front_overhang_m+v.clearance_m+.3,front).intersection(envelope)
            if aisle.is_empty:fail('CIRCULATION_SPACE','저장 외곽 안에 차로를 제안할 공간이 없습니다.')
            proposal['aisles']=[{'id':'generated_aisle','geometry':mapping(aisle),'direction':'BOTH'}]
        if 'walkway_geometry' in generated:
            walk_y=front+depth+charger+half+v.clearance_m+index*policy.minimum_walkway_width_m
            xs=[entry[0],exit[0],*[x['entrance'][0] for x in checked['cores']]]
            corridors=[box(min(xs)-half,walk_y-half,max(xs)+half,walk_y+half)]
            corridors.extend(LineString([(x['entrance'][0],walk_y),x['entrance']]).buffer(half,cap_style='square') for x in checked['cores'])
            walk=unary_union(corridors).intersection(envelope)
            if walk.is_empty:rejected.append({'variant':index,'reason':'보행 공간 없음'});continue
            proposal['walkway_geometry']=mapping(walk)
        links=proposal['core_connections'] or []
        for core in absent:links.append({'building_id':core['building_id'],'core_id':core['id'],'floor_z_m':c.floor_z_m,'walkway_point':core['entrance'],
            'review':'GENERATED_PLANNING_PROPOSAL' if c.data_class=='REAL' else 'SYNTHETIC_ASSUMPTION'})
        proposal['core_connections']=links
        proposal['change_reason']=f'{VERSION}: 저장 지하 {context["id"]}/{context["sha256"]}, 누락 항목만 생성. 도로/구조/법규 승인 아님.'
        try:
            derived=context_result(ParkingContextInput(expected_revision=revision,**proposal),selection)
            if derived['missing']:fail('CIRCULATION_INCOMPLETE',' / '.join(derived['missing']))
            ephemeral={**derived,'id':context['id'],'sha256':context['sha256']}
            for request in proposals(ephemeral,selection):
                candidate=generate(derived,request);evaluation=evaluate_parking(derived,candidate,selection)
                variants.append({'variant':index,'context':copy.deepcopy(derived['input']),'candidate':candidate.model_dump(mode='json'),'evaluation':evaluation})
        except GeometryError as e:rejected.append({'variant':index,'code':e.code,'reason':e.message})
    if not variants:fail('CIRCULATION_NO_PROPOSAL','저장 외곽·출입·고정 코어에서 검사할 주차열을 찾지 못했습니다. 기존 입력을 보존했습니다. '+' / '.join(x['reason'] for x in rejected))
    def rank(r):
        e=r['evaluation'];l=e['ledger']
        return (e['status']!='FAIL',l['test_requirement_status']=='PASS',l['model_verified_stall_count'],-l['excluded_fail_count'])
    result=max(variants,key=rank)
    result['context']['expected_revision']=revision
    result['proposal']={'version':VERSION,'generated_fields':generated,'source_context':{k:context[k] for k in ('id','sha256')},
        'evaluated_candidates':len(variants),'rejected':rejected,'ground_changed':False,'ramps_changed':False,'requires_save':True,
        'candidate_counts':[{'variant':v['variant'],'valid':v['evaluation']['ledger']['model_verified_stall_count'],'demand_status':v['evaluation']['ledger']['test_requirement_status']} for v in variants],
        'scope':'저장 외곽·출입점·차량·치수 정책 안에서 누락된 동향 차로·직교 보행·코어 연결만 제안. 전체 지하/다층/법규·구조 승인 아님'}
    return result

def preview(store,pid,data):
    p=store.get(pid)
    if p['revision']!=data.expected_revision:raise ConflictError()
    c,s=store._context(pid,data.context_id,data.context_sha256)
    result=prepare(c,s,p['revision'])
    if store.get(pid)['revision']!=data.expected_revision:raise ConflictError()
    return result
