"""Explicit owner-reviewed, source-bound REAL calculation conditions.

An attestation permits conditional computation, never statutory certification.
Provider draft/extracted values are not imported by this module.
"""
import json
from datetime import date,datetime,timezone
from uuid import uuid4
from typing import Literal
from pydantic import Field,ValidationError
from .models import StrictInput,PNU,SourceRecord
from .geometry import canonical_hash,GeometryError,fingerprint
from .site_distance import POLICY_MODELS
from .height_measurement import HeightPolicy

UNITS={'HEIGHT':'m','STOREYS':'storeys','COVERAGE':'percent','FAR':'percent','BOUNDARY_SETBACK':'m',
       'AREA_POLICY':'policy','PARKING_DEMAND':'policy',**{key:'policy' for key in POLICY_MODELS}}

class RuleDecision(StrictInput):
    kind:Literal['HEIGHT','STOREYS','COVERAGE','FAR','BOUNDARY_SETBACK','PARKING_DEMAND','AREA_POLICY','DAYLIGHT_BOUNDARY','NORTH_SUNLIGHT','BUILDING_SEPARATION']
    unit:Literal['m','storeys','percent','policy']
    value:float|None=Field(default=None,ge=0,le=1000000,allow_inf_nan=False)
    policy:dict|None=None
    source:SourceRecord
    effective_from:date
    effective_to:date|None=None
    jurisdiction_code:str=Field(pattern=r'^\d{5}$')
    parcel_ids:list[PNU]=Field(min_length=1,max_length=100)
    disposition:Literal['OWNER_REVIEWED','UNRESOLVED','CONFLICT']='UNRESOLVED'
    reviewer:str=Field(min_length=1,max_length=100)
    hierarchy_review:str=Field(min_length=1,max_length=1000)
    applicability_review:str=Field(min_length=1,max_length=1000)
    exception_review:str=Field(min_length=1,max_length=1000)
    clause:str=Field(min_length=1,max_length=300)

class RuleSetInput(StrictInput):
    expected_revision:int=Field(ge=1)
    reference_date:date
    boundary_version_id:str=Field(min_length=1,max_length=100)
    regulatory_site_area_m2:float|None=Field(default=None,gt=0,le=1e8,allow_inf_nan=False)
    area_basis_review:str=Field(min_length=1,max_length=1000)
    decisions:list[RuleDecision]=Field(max_length=30)
    parking_scope:Literal['RESIDENTIAL_ONLY_REVIEWED','MIXED_OR_UNKNOWN']='MIXED_OR_UNKNOWN'

def binding(p):
    return canonical_hash({'site':fingerprint(p),'boundary':p['site'].get('boundary_version_id'),
                           'business_scope':p['business_scope'],'context':p['regulations']['context'],
                           'official_draft':p['regulations'].get('draft_id'),
                           'draft_current':p['regulations'].get('is_current')})

def preview(p,data):
    from .evaluation import AreaPolicy,ParkingPolicy,parking_demand
    if p['data_class']!='REAL':raise GeometryError('REAL_RULE_CLASS','실제 프로젝트 전용 계산조건입니다.')
    if data.boundary_version_id!=p['site'].get('boundary_version_id') or not p['site'].get('boundary_is_current'):
        raise GeometryError('REAL_RULE_BOUNDARY','현재 검토한 소유 경계 버전이 필요합니다.',409)
    if p['revision']!=data.expected_revision:raise GeometryError('REVISION','프로젝트 입력이 바뀌었습니다.',409)
    if str(data.reference_date)!=p['regulations']['context'].get('reference_date'):
        raise GeometryError('REAL_RULE_DATE','프로젝트 법규 검토 기준일과 계산조건 기준일이 같아야 합니다.',409)
    expected=UNITS
    output=[]
    for item in data.decisions:
        d=item.model_dump(mode='json');reasons=[]
        src=item.source
        if src.retention!='USER_OWNED' or src.data_class!='REAL' or any(w in (src.provider+' '+src.reference).lower() for w in ('vworld','브이월드','eum.go.kr','토지이음','synthetic')):
            raise GeometryError('REAL_RULE_SOURCE','보관권한이 있는 실제 검토 기록이 필요합니다. 제공자 일시 후보나 합성자료는 사용할 수 없습니다.')
        if src.as_of is None:reasons.append('SOURCE_DATE')
        if set(item.parcel_ids)!=set(p['site']['selected_parcel_ids']):reasons.append('PARCEL_SCOPE')
        if any(not n.startswith(item.jurisdiction_code) for n in item.parcel_ids):reasons.append('JURISDICTION')
        if not item.effective_from<=data.reference_date or item.effective_to and data.reference_date>item.effective_to:reasons.append('EFFECTIVE_DATE')
        if item.unit!=expected[item.kind]:reasons.append('UNIT')
        if sum(x.kind==item.kind for x in data.decisions)>1:reasons.append('CONFLICT')
        if item.disposition!='OWNER_REVIEWED':reasons.append(item.disposition)
        if item.kind in ('AREA_POLICY','PARKING_DEMAND') or item.kind in POLICY_MODELS:
            if item.policy is None:reasons.append('POLICY_MISSING')
            else:
                model=POLICY_MODELS.get(item.kind) or (AreaPolicy if item.kind=='AREA_POLICY' else ParkingPolicy)
                try:d['policy']=model.model_validate(item.policy).model_dump(mode='json')
                except (ValidationError,ValueError,TypeError,KeyError):raise GeometryError('REAL_RULE_POLICY','면적·주차·거리 계산 정책의 필수 항목과 단위·형상을 확인하세요.')
                if item.kind in POLICY_MODELS and item.value is not None:reasons.append('POLICY_SCALAR_CONFLICT')
                if item.kind=='PARKING_DEMAND':parking_demand(ParkingPolicy(**d['policy']),[],[],set())
        elif item.value is None:reasons.append('VALUE_MISSING')
        elif item.kind=='STOREYS' and item.value!=int(item.value):reasons.append('INTEGER_STOREYS')
        if item.kind=='HEIGHT' and item.policy is not None:
            try:d['policy']=HeightPolicy.model_validate(item.policy).model_dump(mode='json')
            except (ValidationError,ValueError,TypeError):raise GeometryError('REAL_HEIGHT_POLICY','높이 기준면·배치 기준고·전체 포함 정책을 확인하세요.')
        d.update(calculation_enabled=not reasons,unresolved_reasons=reasons,legal_status='UNKNOWN')
        output.append(d)
    return {'format':'REAL_RULESET_1','reference_date':str(data.reference_date),'binding_sha256':binding(p),
            'boundary_version_id':data.boundary_version_id,'regulatory_site_area_m2':data.regulatory_site_area_m2,
            'area_basis_review':data.area_basis_review,'parking_scope':data.parking_scope,'decisions':output,'legal_status':'UNKNOWN',
            'status':'OWNER_REVIEWED_CONDITIONAL','actual_approval':False}

def initialize(store):
    with store.connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS real_rule_versions (id TEXT PRIMARY KEY,project_id TEXT NOT NULL,version INTEGER NOT NULL,body TEXT NOT NULL,UNIQUE(project_id,version))')
        for action in ('UPDATE','DELETE'):
            db.execute(f"CREATE TRIGGER IF NOT EXISTS real_rule_immutable_{action} BEFORE {action} ON real_rule_versions BEGIN SELECT RAISE(ABORT,'Immutable REAL rules'); END")

def attach(store,p):
    p.pop('real_rules',None)
    ref=p.get('real_rule_binding')
    if not ref:return p
    with store.connect() as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='resume_imports'").fetchone():
            imported=db.execute('SELECT body FROM resume_imports WHERE project_id=?',(p['id'],)).fetchone()
            if imported and ref['id'] in json.loads(imported[0]).get('real_rule_versions',[]):return p
    with store.connect() as db:row=db.execute('SELECT body FROM real_rule_versions WHERE id=? AND project_id=?',(ref.get('id'),p['id'])).fetchone()
    if row:
        r=json.loads(row[0]);digest=r.get('sha256')
        if digest!=canonical_hash({k:v for k,v in r.items() if k!='sha256'}) or digest!=ref.get('sha256'):
            raise GeometryError('REAL_RULE_HASH','실제 계산조건 버전의 무결성이 다릅니다.',409)
        if r['binding_sha256']==binding(p) and p['site'].get('boundary_is_current'):
            p['real_rules']=r
    return p

def planning_evidence(r):
    """Source-bound owner conditions for planning, not newly certified statutes."""
    if not r:return [],[],[]
    validate_record(r)
    mapping={'STOREYS':'maximum_storeys','COVERAGE':'coverage_limit_percent','FAR':'far_limit_percent'}
    evidence=[];constraints=[];sources=[]
    for index,d in enumerate(r['decisions']):
        if not d['calculation_enabled']:continue
        key=f"owner-rule:{r['id']}:{index}";sid=key+':source'
        evidence.append({'key':key,'label':d['kind'],'value':d['value'] if d['value'] is not None else d['policy'],
                         'kind':'OWNER_REVIEWED_CONDITION','source_ids':[sid]})
        sources.append({'id':sid,'title':d['source']['title'],'url':d['source']['reference'],
                        'locator':d['clause'],'reference_date':r['reference_date'],'legal_status':'UNKNOWN'})
        # Zero is a prohibitive condition evaluated by P05, never silently made unlimited.
        if d['kind'] in mapping and d['value'] is not None and d['value']>0:
            constraints.append({'field':mapping[d['kind']],'value':d['value'],'evidence_ids':[key]})
    return evidence,constraints,sources

def validate_record(r):
    """Validate retained owner records; imported records remain historical separately."""
    if (r.get('format')!='REAL_RULESET_1' or r.get('legal_status')!='UNKNOWN' or r.get('actual_approval') is not False
        or r.get('status')!='OWNER_REVIEWED_CONDITIONAL' or r.get('sha256')!=canonical_hash({k:v for k,v in r.items() if k!='sha256'})):
        raise GeometryError('REAL_RULE_HASH','계산조건 원본의 상태·해시가 다릅니다.',409)
    expected=UNITS
    try:
        when=date.fromisoformat(r['reference_date'])
        for d in r['decisions']:
            parsed=RuleDecision.model_validate({k:v for k,v in d.items() if k not in ('calculation_enabled','unresolved_reasons','legal_status')})
            src=parsed.source
            if parsed.kind in POLICY_MODELS and parsed.policy is not None:
                POLICY_MODELS[parsed.kind].model_validate(parsed.policy)
            if parsed.kind in POLICY_MODELS and d['calculation_enabled'] and (parsed.policy is None or parsed.value is not None):raise ValueError('distance policy')
            if parsed.kind=='HEIGHT' and parsed.policy is not None:HeightPolicy.model_validate(parsed.policy)
            if src.retention!='USER_OWNED' or src.data_class!='REAL' or any(k in (src.provider+' '+src.reference).lower() for k in ('vworld','브이월드','eum.go.kr','토지이음','synthetic')):
                raise ValueError('source')
            if d['legal_status']!='UNKNOWN' or type(d['calculation_enabled']) is not bool:raise ValueError('status')
            if d['calculation_enabled'] and (d['unresolved_reasons'] or parsed.disposition!='OWNER_REVIEWED' or src.as_of is None or parsed.unit!=expected[parsed.kind]
                or parsed.effective_from>when or parsed.effective_to is not None and parsed.effective_to<when):raise ValueError('enabled')
    except (KeyError,TypeError,ValueError,ValidationError):
        raise GeometryError('REAL_RULE_RECORD','소유자 검토 조건의 보관 형식·출처·적용 기록을 확인하세요.')
    return r

def save(store,pid,data):
    p=store.get(pid);r=preview(p,data)
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute('SELECT revision FROM projects WHERE id=?',(pid,)).fetchone()[0]!=data.expected_revision:
            raise GeometryError('REVISION','프로젝트 입력이 바뀌었습니다.',409)
        r.update(id=str(uuid4()),project_id=pid,version=db.execute('SELECT COALESCE(MAX(version),0)+1 FROM real_rule_versions WHERE project_id=?',(pid,)).fetchone()[0],created_at=datetime.now(timezone.utc).isoformat())
        r['sha256']=canonical_hash(r)
        db.execute('INSERT INTO real_rule_versions VALUES (?,?,?,?)',(r['id'],pid,r['version'],json.dumps(r,ensure_ascii=False)))
        p.pop('real_rules',None);p['real_rule_binding']={k:r[k] for k in ('id','sha256','version')};p['revision']+=1
        db.execute('UPDATE projects SET revision=?,body=? WHERE id=?',(p['revision'],json.dumps(p,ensure_ascii=False),pid))
    return {'project':store.get(pid),'rules':r}

def apply(result,project,versions):
    """Recompute area and parking from P05's validated floor/dwelling inputs."""
    from .evaluation import AreaPolicy,ParkingPolicy,parking_demand
    from shapely.geometry import shape
    from shapely import affinity
    from shapely.ops import unary_union
    r=project.get('real_rules')
    if not r:return result
    validate_record(r)
    if r['sha256']!=canonical_hash({k:v for k,v in r.items() if k!='sha256'}) or r['binding_sha256']!=binding(project):
        raise GeometryError('REAL_RULE_STALE','계산조건이 현재 대지와 다릅니다.',409)
    active={d['kind']:d for d in r['decisions'] if d['calculation_enabled']}
    ledger=result['ledger'];area=r['regulatory_site_area_m2'];cov=[];far=0.;dwellings=[]
    by_floor={(f['building_id'],f['floor_no']):f for f in ledger['floors']}
    ap=AreaPolicy(**active['AREA_POLICY']['policy']) if 'AREA_POLICY' in active else None
    for placement in result['input']['placements']:
        t=next(v['input'] for v in versions if v['id']==placement['template_version_id']);ref=t['reference_point']
        for f in t['floors']:
            floor_area=0.
            plan=next(p for p in t['plans'] if p['id']==f['plan_id'])
            for u in plan['units']:dwellings.append({'id':f"{placement['id']}/{f['floor_no']}/{u['id']}",'building_id':placement['id'],'exclusive_area_m2':u['exclusive_area_m2']})
            if ap:
                for kind,c in [('UNIT',u) for u in plan['units']]+[('CORE',u) for u in plan['cores']]+[(u['kind'],u) for u in plan['parts']]:
                    g=shape(c['geometry'])
                    if kind in ap.far_components_by_floor_kind[f['kind']]:floor_area+=g.area
                    if kind in ap.coverage_components:
                        cov.append(affinity.translate(affinity.rotate(g,placement['rotation_deg'],origin=ref),placement['x_m']-ref[0],placement['y_m']-ref[1]))
            by_floor[placement['id'],f['floor_no']]['owner_reviewed_far_basis_m2']=floor_area if ap else None
            far+=floor_area
    measures={'HEIGHT':max(b['height_m'] for b in result['display']['buildings']),
              'STOREYS':max(sum(f['building_id']==b['id'] for f in ledger['floors']) for b in result['display']['buildings']),
              'COVERAGE':unary_union(cov).area/area*100 if ap and area else None,'FAR':far/area*100 if ap and area else None}
    if result['display']['site']:
        measures['BOUNDARY_SETBACK']=min(shape(b['geometry']).distance(shape(result['display']['site']).boundary) for b in result['display']['buildings'])
    if 'PARKING_DEMAND' in active:
        demand=parking_demand(ParkingPolicy(**active['PARKING_DEMAND']['policy']),dwellings,[],{p['id'] for p in result['input']['placements']})
        if r['parking_scope']!='RESIDENTIAL_ONLY_REVIEWED':
            demand['residential_required']=demand['total_required'];demand['total_required']=None
            demand['missing'].append('부대·비주거 용도의 별도 주차 요구 검토 전')
            for q in demand['quotas']:q['required']=None
        demand['status']='CALCULATED_OWNER_REVIEWED_CONDITIONAL' if demand['total_required'] is not None else 'UNKNOWN'
        demand['legal_status']='UNKNOWN';demand['ruleset_sha256']=r['sha256'];ledger['parking_demand']=demand
    for kind,d in active.items():
        if kind=='HEIGHT':continue
        measured=measures.get(kind)
        if measured is None or d['value'] is None:continue
        ok=measured+1e-7>=d['value'] if kind=='BOUNDARY_SETBACK' else measured<=d['value']+1e-7
        result['checks'].append({'rule_id':'REAL_'+kind,'status':'PASS' if ok else 'FAIL','measured':measured,'limit':d['value'],
                                'reason':'출처에 연결된 소유자 검토 조건 계산 · 법적 적용 확정 아님','evidence':d,'mandatory':True,'details':None})
    if 'HEIGHT' in active:
        from .height_measurement import evaluate as height_evaluate
        height=height_evaluate(result['input']['placements'],versions,active['HEIGHT'])
        result['height_measurement_application']={**height,'ruleset_sha256':r['sha256']}
        result['checks'].append({'rule_id':'REAL_HEIGHT','status':height['model_status'],'measured':height['measured_height_m'],
            'limit':active['HEIGHT']['value'],'reason':height['reason'],'evidence':active['HEIGHT'],'mandatory':True,'details':height})
    from .site_distance import evaluate as distance_evaluate,VERSION as DISTANCE_VERSION
    distances=[]
    for kind,d in active.items():
        if kind not in POLICY_MODELS:continue
        diagnostic=distance_evaluate(result['input']['placements'],versions,d,result['coordinate_system'])
        distances.append(diagnostic)
        # Replace only this implementation placeholder; other missing legal checks remain.
        if kind in ('DAYLIGHT_BOUNDARY','NORTH_SUNLIGHT'):
            result['checks']=[c for c in result['checks'] if c['rule_id']!=kind]
        result['checks'].append({'rule_id':'REAL_'+kind,'status':diagnostic['model_status'],'measured':None,'limit':None,
            'reason':'검토한 경계·기준고·부분 높이·배율에 따른 조건부 거리 계산. 법규 적용 확정 아님',
            'evidence':d,'mandatory':True,'details':diagnostic})
    result['site_distance_application']={'version':DISTANCE_VERSION,'ruleset_sha256':r['sha256'],'conditions':distances,'legal_status':'UNKNOWN'}
    ledger['owner_reviewed_coverage_pct']=measures['COVERAGE'];ledger['owner_reviewed_far_pct']=measures['FAR']
    ledger['owner_reviewed_area_basis']={'site_area_m2':area,'coverage_area_m2':unary_union(cov).area if ap else None,
        'far_area_m2':far if ap else None,'ruleset_id':r['id'],'ruleset_sha256':r['sha256'],'legal_status':'UNKNOWN'}
    result['real_rule_application']={'id':r['id'],'sha256':r['sha256'],'legal_status':'UNKNOWN','decisions':r['decisions']}
    result['status']='FAIL' if any(c['status']=='FAIL' for c in result['checks']) else 'UNKNOWN'
    result['hard_feasible']=False if result['status']=='FAIL' else None
    result['scope_table']=[{'rule_id':c['rule_id'],'status':c['status'],'procedure':c['reason']} for c in result['checks']]
    result['unknown_reasons']=[c['rule_id']+': '+c['reason'] for c in result['checks'] if c['status']=='UNKNOWN']
    return result
