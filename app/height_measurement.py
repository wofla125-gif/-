"""Explicit full-included height model; no statutory exemptions are inferred."""
from typing import Literal
from pydantic import Field
from .models import StrictInput
from .geometry import canonical_hash

VERSION='height-datum-full-included-1'

class HeightPolicy(StrictInput):
    elevation_coordinate_system:str|None=Field(default=None,min_length=1,max_length=200)
    model:Literal['FULL_INCLUDED']
    ground_model:Literal['COMMON_HORIZONTAL_DATUM']
    reference_elevation_m:float=Field(ge=-10000,le=10000,allow_inf_nan=False)
    proposed_base_elevation_m:float=Field(ge=-10000,le=10000,allow_inf_nan=False)
    placement_elevation_convention:Literal['BASE_PLUS_LOCAL_FLOOR_ELEVATION']
    datum_review:str=Field(min_length=1,max_length=1000)
    all_parts_included:Literal[True]


def budget(decision):
    cap=decision['value'];raw=decision.get('policy')
    if raw is None:
        return {'version':VERSION,'status':'DATUM_UNLINKED_ARITHMETIC_ONLY','height_limit_m':cap,
                'available_profile_height_m':cap,'can_evaluate_placed_height':False,'policy_sha256':None}
    p=HeightPolicy.model_validate(raw)
    available=cap-(p.proposed_base_elevation_m-p.reference_elevation_m)
    return {'version':VERSION,'status':'CONDITIONAL_FULL_INCLUDED','height_limit_m':cap,
            'available_profile_height_m':round(available,8),'can_evaluate_placed_height':True,
            'reference_elevation_m':p.reference_elevation_m,'proposed_base_elevation_m':p.proposed_base_elevation_m,
            'policy_sha256':canonical_hash(p.model_dump(mode='json'))}


def evaluate(placements,versions,decision):
    if decision.get('policy') is None:
        return {'version':VERSION,'model_status':'UNKNOWN','measured_height_m':None,'checks':[],
                'reason':'높이 산정 기준면·배치 기준고·전체 부분 포함 정책 미연결. 건물 자체 높이로 대체하지 않습니다.','legal_status':'UNKNOWN'}
    p=HeightPolicy.model_validate(decision['policy']);bank={v['id']:v['input'] for v in versions};rows=[]
    for placement in placements:
        floors=bank[placement['template_version_id']]['floors']
        top=max(placement['base_elevation_m']+f['elevation_m']+f['height_m'] for f in floors)
        measured=top-p.reference_elevation_m
        state='UNKNOWN' if measured<0 else 'PASS' if measured<=decision['value']+1e-7 else 'FAIL'
        rows.append({'building_id':placement['id'],'base_elevation_m':placement['base_elevation_m'],
            'top_elevation_m':top,'reference_elevation_m':p.reference_elevation_m,'measured_height_m':measured,
            'limit_m':decision['value'],'model_status':state})
    state='FAIL' if any(r['model_status']=='FAIL' for r in rows) else 'UNKNOWN' if any(r['model_status']=='UNKNOWN' for r in rows) else 'PASS'
    return {'version':VERSION,'model_status':state,'measured_height_m':max((r['measured_height_m'] for r in rows),default=None),
            'checks':rows,'policy_sha256':canonical_hash(p.model_dump(mode='json')),'legal_status':'UNKNOWN',
            'reason':'검토한 공통 기준면 대비 모든 층·옥탑의 최고점. 지표면 평균·옥탑/필로티 공제·특례 자동 판정 아님'}
