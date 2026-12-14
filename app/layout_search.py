"""P06 finite, reproducible candidate generation. P05 remains the independent judge.

Heuristic steps yield checkpoints, not success. Exhaustive proofs refer only to the
explicit finite anchors/options/count bound and never the continuous or real site.
"""
import copy
import itertools
import json
import math
import random
import time
from collections import Counter
from decimal import Decimal
from functools import reduce
from typing import Annotated, Literal

from pydantic import Field, field_validator
from shapely import affinity
from shapely.geometry import shape
from shapely.ops import unary_union

from .models import StrictInput
from .geometry import canonical_hash, GeometryError
from .building_library import (ID, Number, XY, TemplateInput, evaluate_template,
                               planning_conditions, mix_deviation, mix_counts_match)
from .evaluation import (EvaluationInput, Placement, TestContext, dependencies, evaluate,
                         _transient_trial_project, POLICY as EVALUATION_POLICY)

POLICY={'version':'layout-search-1','archive_capacity_per_class':24,'population_capacity':16,
        'recent_cache_capacity':512,'exhaustive_state_limit':100000,'anchor_limit':200,
        'mode':'maximize dwelling count before secondary compactness','no_count_or_time_success_stop':True,
        'parking_proxy_can_reject':False,'height_variation':'registered complete template versions only'}
WorldNumber=Annotated[float,Field(strict=True,ge=-10000000,le=10000000,allow_inf_nan=False)]
WorldXY=tuple[WorldNumber,WorldNumber]


def fail(code,message,status=422): raise GeometryError(code,message,status)


class Grid(StrictInput):
    x_min_m: float=Field(strict=True,ge=-10000000,le=10000000,allow_inf_nan=False)
    x_max_m: float=Field(strict=True,ge=-10000000,le=10000000,allow_inf_nan=False)
    y_min_m: float=Field(strict=True,ge=-10000000,le=10000000,allow_inf_nan=False)
    y_max_m: float=Field(strict=True,ge=-10000000,le=10000000,allow_inf_nan=False)
    step_m: Decimal=Field(gt=0,le=100000,allow_inf_nan=False,max_digits=16,decimal_places=6)


class SearchInput(StrictInput):
    floor_profiles:list[dict]=Field(default_factory=list,max_length=12,exclude_if=lambda v:not v)
    floor_profile_scope:dict|None=Field(default=None,exclude_if=lambda v:v is None)
    expected_revision: int=Field(ge=1,strict=True)
    name: str=Field(min_length=1,max_length=120)
    data_class: Literal['REAL','SYNTHETIC_TEST']
    unit: Literal['m']
    axis_order: Literal['xy']
    template_version_ids: list[ID]=Field(min_length=1,max_length=12)
    anchors: list[WorldXY] | None=Field(default=None,min_length=1,max_length=200)
    grid: Grid | None=None
    rotations_deg: list[float]=Field(min_length=1,max_length=36)
    max_buildings: int=Field(ge=1,le=50,strict=True)
    base_elevation_m: Number=0
    strategy: Literal['HEURISTIC','EXHAUSTIVE']='HEURISTIC'
    heuristic_profile: Literal['BALANCED','REPAIR_SPACING','DIVERSIFY_ROTATION','REUSE_BEST']='BALANCED'
    seed: int=Field(ge=0,le=2**32-1,strict=True)
    diversity_distance_m: float=Field(gt=0,le=1000,allow_inf_nan=False)
    test_context: TestContext | None=None
    seed_candidates: list[list[Placement]]=Field(default_factory=list,max_length=5)
    change_reason: str=Field(min_length=1,max_length=500)

    @field_validator('rotations_deg',mode='before')
    @classmethod
    def angles(cls,v):
        if not isinstance(v,list) or not v or len(v)!=len(set(v)) or any(isinstance(x,bool) or not isinstance(x,(int,float)) or not math.isfinite(x) or not 0<=x<360 for x in v):
            raise ValueError('회전 목록을 확인하세요.')
        return v


class SearchStep(StrictInput):
    expected_run_revision: int=Field(ge=1,strict=True)
    attempts: int=Field(default=4,ge=1,le=8,strict=True)


class SearchControl(StrictInput):
    expected_run_revision: int=Field(ge=1,strict=True)
    action: Literal['PAUSE','RESUME','CANCEL']


def anchors_for(data):
    if (data.anchors is None)==(data.grid is None): fail('SEARCH_COORDINATES','명시 좌표 또는 유한 격자 중 하나를 지정하세요.')
    if data.anchors is not None:
        rows=[tuple(x) for x in data.anchors]
    else:
        g=data.grid;step=g.step_m
        if g.x_max_m<g.x_min_m or g.y_max_m<g.y_min_m: fail('SEARCH_BOUNDS','격자 최소·최대 범위를 확인하세요.')
        nx=int((Decimal(str(g.x_max_m))-Decimal(str(g.x_min_m)))//step)+1
        ny=int((Decimal(str(g.y_max_m))-Decimal(str(g.y_min_m)))//step)+1
        if nx*ny>POLICY['anchor_limit']: fail('SEARCH_DOMAIN_LIMIT','격자 위치 수가 요청 한도를 넘습니다. 더 큰 격자 간격 또는 명시 위치를 사용하세요.')
        rows=[(float(Decimal(str(g.x_min_m))+step*i),float(Decimal(str(g.y_min_m))+step*j)) for j in range(ny) for i in range(nx)]
    if len(rows)!=len(set(rows)): fail('SEARCH_DUPLICATE_ANCHOR','후보 위치가 중복됐습니다.')
    return sorted(rows,key=lambda p:(p[1],p[0]))


def normalized(placements):
    rows=[dict(p) for p in placements]
    for p in rows:
        for k in ['x_m','y_m','rotation_deg','base_elevation_m']:p[k]=float(p.get(k,0)) or 0.0
    rows.sort(key=lambda p:(p['template_version_id'],p['x_m'],p['y_m'],p['rotation_deg'],p.get('base_elevation_m',0)))
    return [{**p,'id':f'b{i+1}'} for i,p in enumerate(rows)]


def candidate_key(placements,profiles=None):
    rows=[{k:v for k,v in p.items() if k!='id'} for p in normalized(placements)]
    return canonical_hash({'placements':rows,'floor_profiles':[p['sha256'] for p in profiles]} if profiles else rows)


def evaluation_input(data,project,placements):
    return EvaluationInput(expected_revision=project['revision'],candidate_key='candidate_'+candidate_key(placements,data.floor_profiles)[:32],
        name=data.name,data_class=data.data_class,unit='m',axis_order='xy',placements=normalized(placements),
        test_context=data.test_context,floor_profiles=data.floor_profiles,change_reason=data.change_reason)


def prepare(data,project,versions,boundary=None,*,transient_trial=False):
    if data.data_class!=project['data_class']: fail('SEARCH_CLASS','프로젝트와 탐색의 실제·시험 구분이 다릅니다.')
    if transient_trial: _transient_trial_project(project,boundary,data.test_context)
    if data.test_context and data.test_context.other_uses:fail('SEARCH_OTHER_USE_BINDING','비주거 용도의 공간·동 참조를 고정한 탐색 프로그램은 아직 지원하지 않습니다.')
    original_versions=versions
    from .floor_profiles import resolve
    versions,_=resolve(project,versions,data.floor_profiles)
    anchors=anchors_for(data)
    conditions=planning_conditions(project)
    if conditions is not None and (project['planning_brief'].get('status') != 'CONDITIONAL' or project['planning_brief'].get('is_current') is False):
        fail('PLANNING_BRIEF_STALE','사업 계획조건이 현재 입력과 일치하지 않습니다. 새 계획조건으로 탐색하세요.',409)
    if len(set(data.template_version_ids))!=len(data.template_version_ids): fail('SEARCH_TEMPLATE_DUPLICATE','주동 버전이 중복됐습니다.')
    selected=set(project['library']['selected_version_ids']);bank={};options=[];excluded=[]
    for vid in sorted(data.template_version_ids) if conditions is not None else data.template_version_ids:
        row=next((v for v in versions if v['id']==vid),None)
        if row is None or vid not in selected: fail('UNPINNED_TEMPLATE','현재 프로젝트에서 고정한 주동만 탐색할 수 있습니다.')
        # P05 validates integrity, provenance and policy, not this generator.
        angles=[a for a in data.rotations_deg if a in row['input']['allowed_rotations_deg']]
        if not angles: fail('SEARCH_ANGLE','각 주동에 하나 이상의 등록된 허용 회전이 필요합니다.')
        checked=evaluate(evaluation_input(data,project,[{'id':'b1','template_version_id':vid,'x_m':anchors[0][0],'y_m':anchors[0][1],
                         'rotation_deg':angles[0],'base_elevation_m':data.base_elevation_m}]),project,original_versions,boundary,transient_trial=transient_trial)
        if checked['display']['site'] is None: fail('SEARCH_SITE_REQUIRED','유한 탐색에는 현재 소유 경계 또는 명시 시험 경계가 필요합니다.',409)
        if project['data_class']=='REAL':
            from .design_orientation import evaluate as orientation_evaluate,north_at
            north=north_at(shape(checked['display']['site']),boundary['calculation']['crs'] if boundary else None)
            angles=[a for a in angles if orientation_evaluate(row['input'],a,north)['status']=='PASS']
            if not angles:
                excluded.append({'version_id':vid,'rule_ids':['USER_WINDOW_ORIENTATION']});continue
        incompatible=[r['rule_id'] for r in checked['checks'] if r['rule_id'] in {'PLANNING_UNIT_TYPES','PLANNING_EXCLUSIVE_AREA','PLANNING_STOREYS'} and r['status']=='FAIL']
        if incompatible:
            excluded.append({'version_id':vid,'rule_ids':incompatible});continue
        counts=checked['ledger']['unit_counts']
        local=unary_union([shape(p['outline']) for p in row['input']['plans'] if p['id'] in {f['plan_id'] for f in row['input']['floors']}])
        bank[vid]={'row':row,'source_sha256':next(v['sha256'] for v in original_versions if v['id']==vid),'counts':counts,'units':sum(counts.values()),'local':local,'reference':tuple(row['input']['reference_point'])}
        options.extend((vid,float(a)) for a in angles)
    if not bank:
        fail('SEARCH_EMPTY_COMPATIBLE_LIBRARY','사업 계획조건의 실제 전용면적·주택형·층수를 만족하는 완성 주동이 없습니다. 주동 도형을 임의 변경하지 않고 호환 라이브러리가 필요합니다.',409)
    if len({bank[v]['row']['template_key'] for v in bank})!=len(bank): fail('SEARCH_VERSION_CONFLICT','동일 주동 키의 여러 버전을 한 탐색에 혼합하지 마세요.')
    states=(1+len(options))**len(anchors)
    if data.strategy=='EXHAUSTIVE' and states>POLICY['exhaustive_state_limit']:
        fail('SEARCH_EXHAUSTIVE_LIMIT','전수 검사 범위가 요청 한도를 넘습니다. 범위를 줄이거나 반복 탐색을 사용하세요.')
    anchor_set=set(anchors)
    for seed in data.seed_candidates:
        rows=[p.model_dump(mode='json') for p in seed]
        validate_genotype(data,rows,anchor_set,set(options))
    site=shape(checked['display']['site']);ctx=data.test_context
    result = {'anchors':anchors,'options':options,'bank':bank,'site':site,
            'buildable':shape(ctx.buildable_geometry) if ctx and ctx.buildable_geometry else None,
            'reserved':[shape(f.geometry) for f in ctx.facilities or []] if ctx else [],
            'rules':{r.kind:r for r in ctx.rules} if ctx else {},'states':states,
            'upper':min(data.max_buildings,len(anchors))*max(b['units'] for b in bank.values())}
    if project['data_class']=='REAL' and data.floor_profiles:
        active={d['kind']:d for d in project['real_rules']['decisions'] if d['calculation_enabled']}
        result['real_distance_rules']={k:v for k,v in active.items() if k in {'DAYLIGHT_BOUNDARY','NORTH_SUNLIGHT','BUILDING_SEPARATION'}}
        result['real_numeric_rules']={k:v['value'] for k,v in active.items() if v['value'] is not None}
        result['coordinate_system']=boundary['calculation']['crs']
    if conditions is not None:
        result.update(planning_conditions=conditions,excluded_templates=excluded)
    if transient_trial and project.get('trial_separation_policy'):
        result['trial_separation_profile']=copy.deepcopy(project['trial_separation_policy'])
    return result


def validate_genotype(data,rows,anchor_set,options):
    if not rows or len(rows)>data.max_buildings: fail('SEARCH_GENOTYPE','동 수가 명시한 탐색 범위를 벗어났습니다.')
    positions=[]
    for p in rows:
        pos=(p['x_m'],p['y_m']);positions.append(pos)
        if pos not in anchor_set or (p['template_version_id'],p['rotation_deg']) not in options or p.get('base_elevation_m',0)!=data.base_elevation_m:
            fail('SEARCH_GENOTYPE','배치가 고정한 좌표·주동·회전·표고 범위를 벗어났습니다.')
    if len(positions)!=len(set(positions)):fail('SEARCH_GENOTYPE','한 후보 위치에는 주동 하나만 배치할 수 있습니다.')


def model_scope(data,prepared):
    result = {'strategy':data.strategy,'anchor_count':len(prepared['anchors']),'option_count':len(prepared['options']),
            'max_buildings':data.max_buildings,'total_assignment_states':str(prepared['states']),
            'combinatorial_upper_units':prepared['upper'],
            'upper_basis':'min(명시 최대 동 수, 위치 수) × 원입력 재계산 주동당 최대 세대수. 이격·구성 등 제약을 무시한 안전한 조합 상한',
            'proof_scope':'고정한 주동/층 구성·좌표·각도·최대 동 수·P05 규칙의 유한 모델 내부. 연속 공간/실대지의 최적 증명 아님',
            'floor_profiles':[{'version_id':v,'storeys':len(b['row']['input']['floors']),'unit_counts':b['counts']} for v,b in prepared['bank'].items()]}
    if 'planning_conditions' in prepared:
        result.update(planning_conditions=prepared['planning_conditions'].model_dump(mode='json'),excluded_templates=prepared['excluded_templates'])
    return result


def initial_state(data,prepared):
    return {'status':'PAUSED_RESOURCE','attempts':0,'evaluations':0,'duplicate_hits':0,'empty_or_out_of_count_states':0,
            'resource_unresolved_candidates':0,
            'cursor':0,'rng_counter':0,'rng_scheme':'seed and attempt counter; python Random v3',
            'archives':{'verified':[],'conditional':[]},'count_leaders':{'verified':{},'conditional':{}},
            'population':[],'recent_keys':[],
            'failed_by_rule':{},'unknown_by_rule':{},'elapsed_seconds':0.,'proof':None,'model_scope':model_scope(data,prepared),
            'parking_risk':{'status':'UNKNOWN','capacity_upper_bound':None,'can_prove_infeasible':False,
                'reason':'지하 외곽·램프·구조·유효 주차 생성 전. 필요량만 기록하며 임의 수용량 추정으로 후보를 폐기하지 않음'}}


def placement(vid,angle,pos,data):
    return {'id':'pending','template_version_id':vid,'x_m':float(pos[0]),'y_m':float(pos[1]),'rotation_deg':angle,'base_elevation_m':data.base_elevation_m}


def envelope(p,prepared):
    b=prepared['bank'][p['template_version_id']];g=affinity.rotate(b['local'],p['rotation_deg'],origin=b['reference'])
    return affinity.translate(g,p['x_m']-b['reference'][0],p['y_m']-b['reference'][1])


def numeric_rule(prepared,key):
    r=prepared['rules'].get(key)
    return r.value if r and r.applicability=='APPLIES' and r.evidence is not None else prepared.get('real_numeric_rules',{}).get(key)


def compositions(prepared,max_b):
    if 'planning_conditions' in prepared:
        return adaptive_compositions(prepared,max_b)
    bank=prepared['bank'];ids=list(bank);out=[]
    for a in ids:
        da=7*bank[a]['counts']['59']-3*bank[a]['counts']['84']
        if da==0: out.extend([[a]*n for n in range(1,max_b+1)])
        for b in ids:
            db=7*bank[b]['counts']['59']-3*bank[b]['counts']['84']
            if a>=b or da*db>=0:continue
            divisor=math.gcd(abs(da),abs(db));na=abs(db)//divisor;nb=abs(da)//divisor
            out.extend([[a]*(na*n)+[b]*(nb*n) for n in range(1,max_b//(na+nb)+1)])
    return sorted(out,key=lambda group:sum(bank[v]['units'] for v in group),reverse=True)


def adaptive_compositions(prepared,max_b):
    """Bounded composition beam seeds; P05 still independently checks every candidate."""
    conditions=prepared['planning_conditions'];bank=prepared['bank'];ids=sorted(bank)
    cached=prepared.setdefault('_composition_cache',{})
    if max_b in cached:return cached[max_b]
    if conditions.mix_policy == 'UNCONSTRAINED':
        cached[max_b]=sorted(([vid]*n for vid in ids for n in range(1,max_b+1)),key=lambda g:(-sum(bank[v]['units'] for v in g),g))
        return cached[max_b]
    targets=conditions.mix_targets
    if not targets or conditions.mix_policy is None:
        return []
    beam=[((),{})];matches=[]
    for _ in range(max_b):
        next_states={}
        for group,counts in beam:
            for vid in ids:
                candidate=tuple(sorted((*group,vid)))
                if candidate in next_states:continue
                added=dict(counts)
                for label,number in bank[vid]['counts'].items():added[label]=added.get(label,0)+number
                next_states[candidate]=added
                if mix_counts_match(added,targets,conditions.mix_policy,conditions.mix_tolerance_percentage_points):
                    matches.append(list(candidate))
        beam=sorted(next_states.items(),key=lambda item:(mix_deviation(item[1],targets)/max(1,sum(item[1].values())),-sum(item[1].values()),item[0]))[:64]
        matches=sorted(matches,key=lambda g:(-sum(bank[v]['units'] for v in g),g))[:256]
    cached[max_b]=sorted(matches,key=lambda g:(-sum(bank[v]['units'] for v in g),g))
    return cached[max_b]


def spread_positions(positions,placed):
    """Visit the whole finite site before retrying the same south-edge cluster."""
    if not positions:return []
    if not placed:
        cx=sum(p[0] for p in positions)/len(positions);cy=sum(p[1] for p in positions)/len(positions)
        return sorted(positions,key=lambda p:((p[0]-cx)**2+(p[1]-cy)**2,p[0],p[1]))
    return sorted(positions,key=lambda p:(-min((p[0]-b['x_m'])**2+(p[1]-b['y_m'])**2 for b in placed),p[0],p[1]))

def row_seed(data,prepared,rng,randomized=False):
    groups=compositions(prepared,min(data.max_buildings,len(prepared['anchors'])) if 'planning_conditions' in prepared else data.max_buildings)
    group=(rng.choice(groups) if randomized else groups[0]) if groups else [rng.choice(list(prepared['bank'])) for _ in range(data.max_buildings)]
    group=list(group)
    if randomized:rng.shuffle(group)
    positions=list(prepared['anchors'])
    if randomized:rng.shuffle(positions)
    existing=[];placed=[];used=set()
    if prepared.get('trial_separation_profile') or prepared.get('real_distance_rules'):
        from .separation_bridge import (pair_fails,generation_budget,consume_budget,
                                        record_generation,GenerationBudgetReached)
        budget=generation_budget(prepared)
        setback=numeric_rule(prepared,'BOUNDARY_SETBACK');gap=numeric_rule(prepared,'BUILDING_SEPARATION')
        try:
            for vid in group:
                angles=[a for v,a in prepared['options'] if v==vid];rng.shuffle(angles)
                found=False
                for pos in spread_positions(positions,placed):
                    if pos in used:continue
                    for angle in angles:
                        consume_budget(prepared,budget,'candidate_positions')
                        p=placement(vid,angle,pos,data);g=envelope(p,prepared)
                        if not prepared['site'].covers(g):continue
                        if prepared['buildable'] is not None and not prepared['buildable'].covers(g):continue
                        if setback is not None and g.distance(prepared['site'].boundary)+1e-7<setback:continue
                        if any(g.intersects(e) or gap is not None and g.distance(e)+1e-7<gap for e in existing):continue
                        if any(g.intersects(e) for e in prepared['reserved']):continue
                        if prepared.get('real_distance_rules'):
                            from .floor_profiles import generation_distance_fails
                            if generation_distance_fails(p,placed,prepared,budget):continue
                        elif pair_fails(p,placed,prepared,budget=budget):continue
                        placed.append(p);existing.append(g);used.add(pos);found=True;break
                    if found:break
        except GenerationBudgetReached:
            pass
        record_generation(prepared,budget,len(placed),len(group))
        # Empty/partial budget yields are not unchecked fallback candidates and
        # do not establish legal suitability, impossibility or search success.
        return placed
    for vid in group:
        angles=[a for v,a in prepared['options'] if v==vid];rng.shuffle(angles)
        found=False
        for pos in positions:
            if pos in used:continue
            for angle in angles:
                p=placement(vid,angle,pos,data);g=envelope(p,prepared)
                if not prepared['site'].covers(g):continue
                if prepared['buildable'] is not None and not prepared['buildable'].covers(g):continue
                setback=numeric_rule(prepared,'BOUNDARY_SETBACK');gap=numeric_rule(prepared,'BUILDING_SEPARATION')
                if setback is not None and g.distance(prepared['site'].boundary)+1e-7<setback:continue
                if any(g.intersects(e) or gap is not None and g.distance(e)+1e-7<gap for e in existing):continue
                if any(g.intersects(e) for e in prepared['reserved']):continue
                if prepared.get('trial_separation_profile'):
                    from .separation_bridge import pair_fails
                    if pair_fails(p,placed,prepared):continue
                placed.append(p);existing.append(g);used.add(pos);found=True;break
            if found:break
    # This construction filter is heuristic only. Exact enumeration never uses it.
    return placed or [placement(*rng.choice(prepared['options']),rng.choice(positions),data)]


def generate(data,prepared,state):
    if prepared.get('trial_separation_profile') and state.get('spacing_repair_queue'):
        return state['spacing_repair_queue'].pop(0)
    counter=state['rng_counter'];state['rng_counter']+=1
    rng=random.Random(int(canonical_hash({'seed':data.seed,'counter':counter})[:16],16))
    if counter<len(data.seed_candidates): return [p.model_dump(mode='json') for p in data.seed_candidates[counter]]
    if data.heuristic_profile=='REPAIR_SPACING' and counter%6 in [0,1,2,3]:
        return row_seed(data,prepared,rng,counter%6!=0)
    if data.heuristic_profile=='DIVERSIFY_ROTATION' and counter%6 in [0,1,2,3]:
        return row_seed(data,prepared,rng,True)
    if counter%6 in [0,1] or not state['population']: return row_seed(data,prepared,rng,counter%6==1)
    if counter%6==2:
        positions=rng.sample(prepared['anchors'],rng.randint(1,min(data.max_buildings,len(prepared['anchors']))))
        return [placement(*rng.choice(prepared['options']),pos,data) for pos in positions]
    rows=copy.deepcopy(rng.choice(state['population'])['placements']);op=rng.choice(['MOVE','ROTATE','REPLACE_PROFILE','ADD','REMOVE'])
    used={(p['x_m'],p['y_m']) for p in rows};free=[p for p in prepared['anchors'] if p not in used]
    index=rng.randrange(len(rows))
    if op=='MOVE' and free: rows[index].update(x_m=float((pos:=rng.choice(free))[0]),y_m=float(pos[1]))
    elif op=='ROTATE':rows[index]['rotation_deg']=rng.choice([a for v,a in prepared['options'] if v==rows[index]['template_version_id']])
    elif op=='REPLACE_PROFILE':rows[index].update(zip(['template_version_id','rotation_deg'],rng.choice(prepared['options'])))
    elif op=='ADD' and free and len(rows)<data.max_buildings:rows.append(placement(*rng.choice(prepared['options']),rng.choice(free),data))
    elif op=='REMOVE' and len(rows)>1:rows.pop(index)
    return rows


def exact_candidate(data,prepared,state):
    radix=len(prepared['options'])+1;index=state['cursor'];state['cursor']+=1;rows=[]
    for pos in prepared['anchors']:
        digit=index%radix;index//=radix
        if digit:rows.append(placement(*prepared['options'][digit-1],pos,data))
    return rows


def rank(row):return (-row['total_units'],row['building_count'],row['footprint_m2'],row['key'])


def similar(a,b,distance):
    """Same profile/rotation multiset, matched within distance, ignoring building IDs."""
    groups=lambda rows:Counter((p['template_version_id'],p['rotation_deg']) for p in rows)
    if groups(a)!=groups(b):return False
    edges={i:[j for j,q in enumerate(b) if (p['template_version_id'],p['rotation_deg'])==(q['template_version_id'],q['rotation_deg']) and math.hypot(p['x_m']-q['x_m'],p['y_m']-q['y_m'])<distance] for i,p in enumerate(a)}
    matches={}
    def augment(i,seen):
        for j in edges[i]:
            if j in seen:continue
            seen.add(j)
            if j not in matches or augment(matches[j],seen):matches[j]=i;return True
        return False
    return all(augment(i,set()) for i in range(len(a)))


def archive_add(archive,row,distance):
    for old in list(archive):
        if similar(old['placements'],row['placements'],distance):
            if rank(row)>=rank(old):return
            archive.remove(old)
    archive.append(row);archive.sort(key=rank)
    if len(archive)>POLICY['archive_capacity_per_class']:
        groups={}
        for r in archive:
            signature=tuple(sorted(Counter((p['template_version_id'],p['rotation_deg']) for p in r['placements']).items()))
            groups.setdefault(signature,r)
        chosen=sorted(groups.values(),key=rank)[:POLICY['archive_capacity_per_class']]
        for r in archive:
            if len(chosen)>=POLICY['archive_capacity_per_class']:break
            if r not in chosen:chosen.append(r)
        archive[:]=sorted(chosen,key=rank)


def remember_count_leader(leaders,row):
    count=str(row['building_count'])
    if count not in leaders or rank(row)<rank(leaders[count]):
        leaders[count]={key:row[key] for key in ('key','placements','building_count','status','total_units',
                                                 'footprint_m2','parking_required','evaluation_sha256')}


def advance(data,state,prepared,project,versions,boundary,attempts,*,transient_trial=False):
    if transient_trial:
        if data.data_class!=project['data_class']: fail('SEARCH_CLASS','프로젝트와 탐색의 실제·시험 구분이 다릅니다.')
        # Validate even an empty/duplicate-only batch, which may never call P05.
        _transient_trial_project(project,boundary,data.test_context)
    state=copy.deepcopy(state);start=time.monotonic()
    if state['status'] not in ['PAUSED_RESOURCE','READY']: fail('SEARCH_STATE','먼저 일시정지 해제하거나 새 탐색을 시작하세요.',409)
    for _ in range(attempts):
        if data.strategy=='EXHAUSTIVE' and state['cursor']>=prepared['states']:break
        rows=exact_candidate(data,prepared,state) if data.strategy=='EXHAUSTIVE' else generate(data,prepared,state)
        state['attempts']+=1
        if not rows or len(rows)>data.max_buildings:
            state['empty_or_out_of_count_states']+=1;continue
        rows=normalized(rows);validate_genotype(data,rows,set(prepared['anchors']),set(prepared['options']))
        key=candidate_key(rows,data.floor_profiles)
        if key in state['recent_keys']:state['duplicate_hits']+=1;continue
        state['recent_keys']=(state['recent_keys']+[key])[-POLICY['recent_cache_capacity']:]
        try:result=evaluate(evaluation_input(data,project,rows),project,versions,boundary,transient_trial=transient_trial)
        except GeometryError as exc:
            if exc.code not in {'EVALUATION_LIMIT','GEOMETRY_LIMIT'}:raise
            state['resource_unresolved_candidates']+=1
            continue
        state['evaluations']+=1
        failed=[r['rule_id'] for r in result['checks'] if r['status']=='FAIL'];unknown=[r['rule_id'] for r in result['checks'] if r['status']=='UNKNOWN']
        if transient_trial and 'SEPARATION_MODEL' in failed:
            from .separation_bridge import repair_candidate
            repair=repair_candidate(rows,result['separation_model'],prepared)
            if repair and candidate_key(repair,data.floor_profiles) not in state['recent_keys']:
                state['spacing_repair_queue']=[repair]
                state['spacing_repairs_proposed']=state.get('spacing_repairs_proposed',0)+1
        for k in failed:state['failed_by_rule'][k]=state['failed_by_rule'].get(k,0)+1
        for k in unknown:state['unknown_by_rule'][k]=state['unknown_by_rule'].get(k,0)+1
        n=result['ledger']['total_units'];mix=next(r['details'] for r in result['checks'] if r['rule_id']=='MIX')
        deviation=float(mix.get('deviation_units') or 0) if 'planning_conditions' in prepared else abs(7*result['ledger']['unit_counts']['59']-3*result['ledger']['unit_counts']['84'])
        gene={'placements':rows,'repair_priority':[len(failed),deviation,-n],'key':key}
        state['population']=[p for p in state['population'] if p['key']!=key]+[gene]
        state['population'].sort(key=lambda p:p['repair_priority'])
        state['population']=state['population'][:POLICY['population_capacity']]
        if not failed:
            parking=result['ledger']['parking_demand']
            row={'key':key,'placements':rows,'total_units':n,'unit_counts':result['ledger']['unit_counts'],'building_count':len(rows),
                 'footprint_m2':result['ledger']['gross_footprint_union_m2'],'test_far_pct':result['ledger']['test_far_pct'],
                 'parking_required':parking['total_required'] if parking else None,'valid_parking_capacity':None,
                 'status':result['status'],'unknown_rule_ids':unknown,'mix_status':mix['status'],'found_at_attempt':state['attempts'],
                 'preview_geometry':json.loads(json.dumps(result['display'])),
                 'evaluation_sha256':canonical_hash(result),'actual_suitability':False}
            if data.floor_profiles:row['floor_composition_review']='SYSTEM_PROPOSAL_NOT_OWNER_REVIEWED'
            if 'separation_model' in result:row['separation_model']=result['separation_model']
            if 'plan_view' in result:row['plan_view']=result['plan_view']
            bucket='verified' if result['status']=='PASS' else 'conditional'
            archive_add(state['archives'][bucket],row,data.diversity_distance_m)
            if 'count_leaders' in state:
                remember_count_leader(state['count_leaders'][bucket],row)
        # Yield a resource checkpoint. This never completes a heuristic run.
        if time.monotonic()-start>2:break
    state['elapsed_seconds']+=time.monotonic()-start
    state['status']='PAUSED_RESOURCE'
    if data.strategy=='EXHAUSTIVE' and state['cursor']>=prepared['states']:
        verified=state['archives']['verified'];conditional=state['archives']['conditional']
        if conditional or state['resource_unresolved_candidates']:
            state['status']='EXHAUSTED_CONDITIONAL';state['proof']=None
        else:
            state['status']='OPTIMUM_PROVEN_DISCRETE' if verified else 'INFEASIBLE_PROVEN_DISCRETE'
            state['proof']={'method':'complete enumeration','raw_assignment_states':str(prepared['states']),
                'evaluated_candidates':state['evaluations'],'optimum_units':verified[0]['total_units'] if verified else None,
                'scope':state['model_scope']['proof_scope'],'actual_site_claim':False}
    return state


def public_run(run,project):
    state=run['state'];current=run['dependencies_sha256']==canonical_hash(dependencies(project)) and run['policy']==POLICY and run['evaluation_policy']==EVALUATION_POLICY
    if project.get('planning_brief') is not None:
        current = current and project['planning_brief'].get('status') == 'CONDITIONAL' and project['planning_brief'].get('is_current') is not False
    result={k:run[k] for k in ['id','project_id','revision','name','data_class','created_at','updated_at','sha256']} | {
        'is_current':current,'input':run['input'],'dependencies':run['dependencies'],'policy':run['policy'],
        'state':{k:v for k,v in state.items() if k not in {'population','recent_keys'}},
        'can_generate_suitable_actual_candidate':False,'result_level':'CONDITIONAL' if state['archives']['conditional'] else 'GEOMETRY_ONLY',
        'note':'검사 범위를 만족한 후보와 중요 항목 미정 후보를 분리. 주차 예비 수용량으로 폐기하지 않음. 상주 백그라운드 워커는 P07 범위.'}
    if run.get('domain_generation') is not None:result['domain_generation']=run['domain_generation']
    return result
