"""Reproducible source-plan compositions; no new owner approval or library writes."""
import copy
from .geometry import canonical_hash,GeometryError
from .building_library import TemplateInput,evaluate_template

VERSION='derived-floor-profile-1'

def fail(message):raise GeometryError('DERIVED_PROFILE',message,409)

def catalog(project,versions):
    from .real_rules import binding,validate_record
    from .height_profiles import preview
    rules=project.get('real_rules')
    if not rules or rules['binding_sha256']!=binding(project):return []
    validate_record(rules)
    active={d['kind']:d for d in rules['decisions'] if d['calculation_enabled']}
    height=active.get('HEIGHT',{}).get('policy') or {}
    coordinate=height.get('elevation_coordinate_system')
    if not coordinate:return []
    for kind in ('DAYLIGHT_BOUNDARY','NORTH_SUNLIGHT','BUILDING_SEPARATION'):
        if kind in active and (active[kind].get('policy') or {}).get('elevation_coordinate_system')!=coordinate:return []
    out=[]
    for group in preview(project,versions,active)['templates']:
        source=next(v for v in versions if v['id']==group['template_version_id'])
        for proposal in group['candidates']:
            if not proposal['roof_geometry_available']:continue
            record={'format':VERSION,'source_template_version_id':source['id'],'source_template_sha256':source['sha256'],
                'plans_sha256':canonical_hash(source['input']['plans']),'ruleset_sha256':rules['sha256'],
                'elevation_coordinate_system':coordinate,'base_elevation_m':height['proposed_base_elevation_m'],
                'geometry_provenance':'REGISTERED_OWNER_REVIEWED_PLANS','composition_review':'SYSTEM_PROPOSAL_NOT_OWNER_REVIEWED',
                'proposal':proposal,'legal_status':'UNKNOWN'}
            record['sha256']=canonical_hash(record);out.append(record)
    return sorted(out,key=lambda r:(r['source_template_version_id'],-r['proposal']['body_unit_count'],r['proposal']['physical_top_height_m'],r['sha256']))

def choose(project,versions,ids,round_index=0):
    rows=catalog(project,versions);selected=[];counts={}
    for vid in sorted(ids):
        choices=[r for r in rows if r['source_template_version_id']==vid]
        if choices:selected.append(choices[round_index%len(choices)]);counts[vid]=len(choices)
    return selected,{'policy':VERSION,'round_index':round_index,'available_compositions_by_source':counts,'excluded_source_ids':sorted(set(ids)-set(counts)),
        'scope':'한 탐색 실행에서 원본별 한 층 구성 고정. 다른 구성은 다음 탐색 실행에서 순환하며 전체 최적 증명 아님.'}

def resolve(project,versions,profiles):
    if not profiles:return versions,{}
    if project['data_class']!='REAL' or len(profiles)>12:fail('파생 층 구성은 실제 원본 주동 최대12종에 연결합니다.')
    expected={r['sha256']:r for r in catalog(project,versions)};resolved=copy.deepcopy(versions);checked={}
    for r in profiles:
        vid=r.get('source_template_version_id')
        if not isinstance(vid,str) or not isinstance(r.get('sha256'),str):fail('층 구성 원본 ID와 해시 형식이 다릅니다.')
        if vid in checked or r!=expected.get(r.get('sha256')):fail('현재 원본·규칙·기준고로 재현되지 않는 층 구성입니다.')
        row=next(v for v in resolved if v['id']==vid)
        raw=copy.deepcopy(row['input']);raw['floors']=copy.deepcopy(r['proposal']['floor_ledger'])
        raw['drawing_review']={'status':'NOT_REVIEWED','note':'원본 평면 재사용. 새 층 구성의 소유자 승인·구조/피난 검토 전'}
        raw['change_reason']='높이 조건에서 재현한 시스템 층 구성 · '+r['sha256']
        check=evaluate_template(TemplateInput(expected_revision=project['revision'],**raw),project,composition_only=True)
        if not check['can_use_for_geometry_generation']:fail('새 층 원장의 기하·연속성·면적 검사가 미완성입니다.')
        row['input']=check['input'];row['sha256']=canonical_hash({k:v for k,v in row.items() if k!='sha256'})
        checked[vid]=check
    return resolved,checked

def scene_versions(versions,profiles):
    # Display only after P05 verification; geometry is always the pinned original.
    rows=copy.deepcopy(versions)
    for p in profiles:
        row=next(v for v in rows if v['id']==p['source_template_version_id'])
        if row['sha256']!=p['source_template_sha256'] or canonical_hash(row['input']['plans'])!=p['plans_sha256']:fail('표시할 원본 평면 해시가 다릅니다.')
        row['input']['floors']=copy.deepcopy(p['proposal']['floor_ledger'])
    return rows


def generation_distance_fails(candidate,placed,prepared,budget):
    from .site_distance import evaluate
    from .separation_bridge import consume_budget
    cache=prepared.setdefault('_real_distance_cache',{})
    versions=[v['row'] for v in prepared['bank'].values()]
    for kind,decision in prepared['real_distance_rules'].items():
        groups=[[candidate,q] for q in placed] if kind=='BUILDING_SEPARATION' else [[candidate]]
        for group in groups:
            key=canonical_hash([kind,group])
            if key not in cache:
                if len(group)==2:consume_budget(prepared,budget,'pair_checks')
                group=[{**p,'id':str(i)} for i,p in enumerate(group)]
                cache[key]=evaluate(group,versions,decision,prepared['coordinate_system'])['model_status']=='FAIL'
                if len(cache)>6000:cache.pop(next(iter(cache)))
            if cache[key]:return True
    return False
