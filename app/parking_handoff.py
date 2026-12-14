"""Read-only selection-to-parking handoff and a single checked proposal entry point."""
import copy
from pydantic import Field
from .models import StrictInput
from .geometry import GeometryError
from .store import ConflictError
from .parking_models import ParkingContextInput
from .parking import context_result

VERSION='parking-handoff-1'
CIRCULATION={'차로 미정','walkway_geometry 미정','core_connections 미정','모든 고정 코어의 지하 연결 가정 필요'}
LABELS={'envelope 미정':'허용 지하 외곽','floor_z_m 미정':'지하 바닥 기준고','ceiling_z_m 미정':'지하 천장 기준고',
    'ground_z_m 미정':'도로 접속 지상 기준고','maximum_depth_m 미정':'최대 굴착 깊이','vehicle 미정':'검토 차량 치수·회전반경',
    'structure 미정':'기둥·기초·설비 등 구조 예약','walkway_geometry 미정':'보행 통로','core_connections 미정':'코어까지 보행 연결',
    '모든 고정 코어의 지하 연결 가정 필요':'각 코어의 지하 연결','독립 진입·진출 램프 필요':'도로에 접속할 진입·진출 램프',
    '차로 미정':'차로','실제 주차 기획 기준 미정':'주차 치수·주행·보행 기준','assumptions 미정':'시험 주차 기준'}
PREREQUISITES=['허용 지하 외곽','도로에 접속할 진입·진출 램프','바닥·천장·지상 기준고와 최대 굴착 깊이',
    '검토 차량 치수·회전반경','주차 치수·주행·보행 기준','기둥·기초·설비 등 구조 예약','자료 출처·기준일·적용범위']

class HandoffInput(StrictInput):
    expected_revision:int=Field(ge=1)
    selected_layout_id:str=Field(min_length=1,max_length=100)
    selected_layout_sha256:str=Field(pattern=r'^[a-f0-9]{64}$')
    context_id:str=Field(min_length=1,max_length=100)
    context_sha256:str=Field(pattern=r'^[a-f0-9]{64}$')
    variant:int=Field(default=0,ge=0,le=2)


def inspect(store,pid,context_id=None):
    p=store.get(pid)
    result={'version':VERSION,'project_id':pid,'input_revision':p['revision'],'selected_layout':None,'context':None,
        'next_action':'SELECT_LAYOUT','can_prepare':False,'transferred':None,'required_inputs':[],
        'generated_inputs':[],'legal_status':'UNKNOWN','actual_valid_capacity':None,'writes_database':False,
        'reason':'배치 후보를 직접 선택하면 해당 층 원장·주차 요구·코어를 연결합니다.'}
    ref=p.get('selected_layout')
    if not ref:return result
    selected=store.get_selection(pid,ref['id']);s=selected['snapshot']
    result['selected_layout']={k:s[k] for k in ('id','version','sha256')}
    if not selected['is_current'] or ref['sha256']!=s['sha256']:
        result.update(next_action='RESELECT_LAYOUT',reason='선택 배치가 이전 조건입니다. 현재 조건으로 재검사·선택해야 주차를 연결할 수 있습니다.')
        return result
    ledger=s['evaluation']['ledger'];cores={}
    for floor in s['scene']['floors']:
        for core in floor['cores']:
            cores.setdefault((floor['building_id'],core['id']),{'building_id':floor['building_id'],'core_id':core['id'],
                'entrance':core.get('entrance'),'basement_anchor':core.get('basement_anchor'),'basement_level_m':core.get('basement_level_m')})
    result['transferred']={'total_units':ledger['total_units'],'floor_ledger_count':len(ledger['floors']),
        'core_count':len(cores),'cores':list(cores.values()),'parking_demand':copy.deepcopy(ledger.get('parking_demand')),
        'coordinate_system':s['site_reference']['coordinate_system'],
        'floor_composition_review':s['evaluation'].get('floor_composition_review'),'source_selection_sha256':s['sha256']}
    if context_id:
        entry=store.parking_context(pid,context_id)
        if not entry['is_current'] or entry['context']['selected_layout']['sha256']!=s['sha256']:
            raise GeometryError('STALE_PARKING_CONTEXT','지하 입력이 현재 선택 배치와 다릅니다.',409)
    else:
        entry=next((row for row in store.parking_contexts(pid) if row['is_current'] and row['context']['selected_layout']['sha256']==s['sha256']),None)
    if entry is None:
        result.update(next_action='CREATE_CONTEXT',required_inputs=PREREQUISITES,
            reason='세대수·주차 요구·코어는 연결했습니다. 지하 외곽과 도로 출입·기준 입력이 필요합니다. 지상 경계를 지하 외곽으로 임의 대체하지 않습니다.')
    else:
        c,s=store._context(pid,entry['context']['id'],entry['context']['sha256'])
        result['context']={k:c[k] for k in ('id','version','sha256','name')}
        checked=context_result(ParkingContextInput(expected_revision=p['revision'],**c['input']),s)
        missing=checked['missing'];required=[LABELS.get(x,x) for x in missing if x not in CIRCULATION]
        generated=[LABELS.get(x,x) for x in missing if x in CIRCULATION]
        if not checked['cores'] or any(x.get('entrance') is None for x in checked['cores']):required.append('고정 코어 출입점')
        ramps=c['input']['ramps'];entry_ramp=next((r for r in ramps if r['role']=='ENTRY'),None);exit_ramp=next((r for r in ramps if r['role']=='EXIT'),None)
        supported=False
        if entry_ramp and exit_ramp:
            a=entry_ramp['centerline'][-1];b=exit_ramp['centerline'][0];supported=abs(a[1]-b[1])<=1e-7 and a[0]<b[0]
        if not required and not supported:required.append('동일 동향 직선 차로에 접속하는 진입·진출 조건: 현재 자동 생성 범위 밖')
        result.update(required_inputs=list(dict.fromkeys(required)),generated_inputs=list(dict.fromkeys(generated)))
        result.update(next_action='COMPLETE_INPUT' if required else 'PREPARE_CIRCULATION' if generated else 'GENERATE_ROWS',can_prepare=not required,
            reason='필요 입력을 보완하면 주차안을 준비할 수 있습니다.' if required else '저장된 외곽·출입·정책을 유지하고 누락된 차로·보행 연결과 주차열을 제안합니다.' if generated else '현재 지하 조건에서 주차열을 생성하고 차량·보행 경로를 검사합니다.')
    if store.get(pid)['revision']!=p['revision']:raise ConflictError()
    return result


def prepare(store,pid,data):
    p=store.get(pid)
    if p['revision']!=data.expected_revision:raise ConflictError()
    if (p.get('selected_layout') or {}).get('id')!=data.selected_layout_id or p['selected_layout']['sha256']!=data.selected_layout_sha256:
        raise GeometryError('STALE_GROUND_SELECTION','선택 배치가 바뀌었습니다. 새 선택으로 다시 준비하세요.',409)
    handoff=inspect(store,pid,data.context_id)
    if not handoff['context'] or handoff['context']['sha256']!=data.context_sha256:
        raise GeometryError('PARKING_CONTEXT_HASH','지하 입력 버전이 바뀌었습니다.',409)
    if not handoff['can_prepare']:raise GeometryError('PARKING_HANDOFF_INPUT',' / '.join(handoff['required_inputs']) or handoff['reason'],409)
    if handoff['next_action']=='PREPARE_CIRCULATION':
        from .parking_circulation import preview,CirculationInput
        result=preview(store,pid,CirculationInput(expected_revision=p['revision'],context_id=data.context_id,context_sha256=data.context_sha256))
        requires_save=True
    else:
        from .parking_auto import generate,AutoParkingInput
        result=generate(store,pid,AutoParkingInput(context_id=data.context_id,context_sha256=data.context_sha256,variant=data.variant))
        requires_save=False
    if store.get(pid)['revision']!=p['revision']:raise ConflictError()
    return {**result,'handoff':handoff,'requires_context_save':requires_save,'writes_database':False,'ground_changed':False}
