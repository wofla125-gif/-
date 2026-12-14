"""Height budget -> source-plan floor ledgers, without inventing plan geometry.

These are read-only composition proposals, not registered/reviewed final profiles.
Missing roof plans stay missing; original floor schedules and selections are intact.
"""
from collections import Counter
from decimal import Decimal
from .geometry import canonical_hash
from .height_budget import scenarios
from .building_library import TemplateInput,evaluate_template

VERSION='height-plan-ledger-preview-3'
MAX_TEMPLATES=4
MAX_FLOORS=200


def preview(project,versions,active_rules):
    from .height_measurement import budget as height_budget
    height_rule=active_rules.get('HEIGHT')
    measurement=height_budget(height_rule) if height_rule else None
    return _compose(project,versions,measurement,active_rules.get('STOREYS',{}).get('value'),
                    (project.get('real_rules') or {}).get('sha256'))


def dated_preview(project,versions,height,storeys):
    measurement={'status':'DATED_SOURCE_ARITHMETIC','height_limit_m':height,
                 'available_profile_height_m':height,'can_evaluate_placed_height':False,'policy_sha256':None}
    return _compose(project,versions,measurement,storeys,None)


def _compose(project,versions,measurement,limit,ruleset_sha256):
    result={'version':VERSION,'input_revision':project['revision'],'status':'HEIGHT_LIMIT_MISSING','templates':[],'omitted_template_count':0,
        'legal_status':'UNKNOWN','can_generate_design':False,'writes_library':False,
        'scope':'등록 평면의 층별 구성 미리보기. 허용 층수·구조/피난·완성 주동 승인 아님.'}
    if measurement is None:return result
    selected=set(project['library']['selected_version_ids'])
    bank=sorted((v for v in versions if v['id'] in selected),key=lambda v:v['id'])
    result['omitted_template_count']=max(0,len(bank)-MAX_TEMPLATES)
    result['status']='CONDITIONAL_FLOOR_LEDGERS' if bank else 'REGISTERED_PLAN_MISSING'
    result['height_measurement']=measurement
    height=result['height_measurement']['available_profile_height_m']
    if height<0:
        result['status']='HEIGHT_BUDGET_BELOW_BASE';return result
    # Reserve one physical roof segment conservatively. Its statutory storey
    # treatment remains unknown, so never claim the body alone exhausts the cap.
    body_limit=min(MAX_FLOORS-1,max(0,int(limit)-1)) if limit is not None else MAX_FLOORS-1
    budget=scenarios(height,body_limit);unbounded=scenarios(height,max(0,int(limit)-1) if limit is not None else None)
    bound_hit=any(r['body_storeys']>MAX_FLOORS-1 for r in unbounded['rows'])
    for source in bank[:MAX_TEMPLATES]:
        record={'template_version_id':source['id'],'template_sha256':source['sha256'],'name':source['name'],
            'status':'NEEDS_PLAN_REVIEW','candidates':[],'missing':[],
            'ruleset_sha256':ruleset_sha256,'model_floor_limit_reached':bound_hit}
        result['templates'].append(record)
        if source['sha256']!=canonical_hash({k:v for k,v in source.items() if k!='sha256'}):
            record['missing'].append('SOURCE_VERSION_HASH');continue
        if source.get('project_scope_sha256')!=canonical_hash(project['business_scope']):
            record['missing'].append('SOURCE_SCOPE_CHANGED');continue
        checked=evaluate_template(TemplateInput(expected_revision=project['revision'],**source['input']),project)
        if not checked['can_use_for_geometry_generation']:
            record['missing'].append('SOURCE_GEOMETRY_INCOMPLETE');continue
        raw=source['input'];floors=sorted(raw['floors'],key=lambda f:f['floor_no']);plans={p['id']:p for p in raw['plans']}
        counts=Counter(f['plan_id'] for f in floors if f['kind']=='RESIDENTIAL')
        choices=[p for p,n in counts.items() if n==max(counts.values(),default=0)]
        if len(choices)!=1:record['missing'].append('TYPICAL_PLAN_AMBIGUOUS');continue
        typical=choices[0]
        roofs={f['plan_id'] for f in floors if f['kind']=='ROOF'}
        roof=next(iter(roofs)) if len(roofs)==1 else None
        if roof is None:record['missing'].append('ROOF_PLAN_MISSING_OR_AMBIGUOUS')
        lower=[f for f in floors if f['kind']!='ROOF']
        repeated=[i for i,f in enumerate(lower) if f['kind']=='RESIDENTIAL' and f['plan_id']==typical]
        first,last=repeated[0],repeated[-1]
        upper=lower[last+1:]
        if repeated!=list(range(first,last+1)):
            record['missing'].append('INTERRUPTED_TYPICAL_PLAN_RUN');continue
        if upper and any(f['height_m']!=lower[last]['height_m'] for f in upper):
            record['missing'].append('SPECIAL_UPPER_STOREY_HEIGHT_REVIEW');continue
        record['status']='CONDITIONAL_PLAN_COMPLETE' if roof else 'ROOF_PLAN_REQUIRED'
        for row in budget['rows']:
            n=len(row['lower_storey_heights_m'])
            repeats=row['typical_storey_count']-len(upper)
            if n<first or n>last+1 or repeats<1:continue
            schedule=[];elevation=Decimal('0');units={}
            roles=[(lower[i]['plan_id'],lower[i]['kind'],h) for i,h in enumerate(row['lower_storey_heights_m'])]
            roles += [(typical,'RESIDENTIAL',2.85)]*repeats
            roles += [(f['plan_id'],f['kind'],2.85) for f in upper]
            roles += [(roof,'ROOF',row['roof_structure_height_m'])]
            for index,(pid,kind,h) in enumerate(roles,1):
                schedule.append({'floor_no':index,'kind':kind,'plan_id':pid,'elevation_m':float(elevation),'height_m':h})
                elevation+=Decimal(str(h))
                if pid:
                    for u in plans[pid]['units']:units[u['type_label']]=units.get(u['type_label'],0)+1
            assert elevation<=Decimal(str(height)) and len(schedule)<=MAX_FLOORS
            proposal={'source_template_version_id':source['id'],'source_template_sha256':source['sha256'],
                'height_limit_m':measurement['height_limit_m'],'available_profile_height_m':height,'height_measurement':result['height_measurement'],'physical_top_height_m':float(elevation),'body_storeys':len(schedule)-1,
                'lower_storey_heights_m':row['lower_storey_heights_m'],'typical_storey_count':row['typical_storey_count'],
                'roof_structure_height_m':row['roof_structure_height_m'],'elevation_origin':'PROPOSED_BASE_0_M_NOT_LEGAL_DATUM',
                'physical_segments_including_roof':len(schedule),'roof_statutory_storey_count':None,
                'floor_ledger':schedule,'body_unit_counts':units,'body_unit_count':sum(units.values()),
                'roof_geometry_available':bool(roof),'plane_geometry_changed':False,'registered_profile':False,
                'legal_storeys':None,'legal_status':'UNKNOWN','floor_composition_review':'SYSTEM_PROPOSAL_NOT_OWNER_REVIEWED'}
            proposal['sha256']=canonical_hash(proposal);record['candidates'].append(proposal)
    return result
