"""Bounded exact-identity JSON backup. No SQL/schema, provider blobs or active jobs are imported."""
import json,math,os,re,hashlib
from urllib.parse import urlsplit,parse_qs
from .geometry import GeometryError,canonical_hash
from .worker_store import now

TABLES={
 'projects':['id','revision','body'],
 'site_versions':['id','project_id','version','body'],
 'rule_drafts':['id','project_id','version','body'],
 'template_versions':['id','project_id','template_key','version','body'],
 'evaluation_versions':['id','project_id','version','body'],
 'search_runs':['id','project_id','revision','body'],
 'search_checkpoints':['id','run_id','sequence','body'],
 'search_recoveries':['id','run_id','body'],
 'selected_layout_versions':['id','project_id','version','body'],
 'parking_context_versions':['id','project_id','version','body'],
 'structure_planning_versions':['id','project_id','version','body'],
 'parking_plan_versions':['id','project_id','version','body'],
 'parking_integration_versions':['id','project_id','version','body']}
OPTIONAL_TABLES={'real_rule_versions':['id','project_id','version','body']}
POLICY={'format':'SITE_PROJECT_RESUME_V1','version':1,'maximum_bytes':32*1024*1024,
 'maximum_rows':10000,'autostart':False,'overwrite_existing':False,'imported_results':'HISTORICAL_REINSPECTION_REQUIRED'}
CORRUPT_HISTORY='CORRUPT_HISTORY_NOT_RESTORED_OR_DELETED'
OMITTED_HISTORY='NORMAL_HISTORY_OMITTED_SOURCE_RETAINED'
HISTORY_FORMAT='SITE_RESUME_HISTORY_METADATA_V1'
# Leave room for source versions, exclusion receipts and JSON string escaping.
CHECKPOINT_TARGET_BYTES=24*1024*1024

def bad(code='ARCHIVE_INVALID',message='재개 파일의 형식·무결성·자료 구분·참조를 확인하세요.',status=422):
    raise GeometryError(code,message,status)

def privacy(value,data_class=None):
    """Fail closed, without echoing a credential or removing bytes from a sealed record."""
    forbidden={'api_key','apikey','access_token','authorization','password','secret','raw_response','response_body','excerpt','attachment_bytes','original_file_bytes','tile_bytes'}
    secrets=[v for k in ['VWORLD_API_KEY','LAW_API_OC','OPENAI_API_KEY','KOREAN_LAW_MCP_API_KEY'] if (v:=os.environ.get(k)) and len(v)>=6]
    count=[0]
    def visit(v):
        count[0]+=1
        if count[0]>1500000:bad('ARCHIVE_LIMIT','재개 자료의 항목 수 한도를 초과했습니다.')
        if isinstance(v,dict):
            if any(str(k).lower() in forbidden for k in v):bad('PRIVATE_DATA','인증정보 또는 보관 제한 자료가 있어 내보내기/복원을 거부했습니다.')
            if data_class and v.get('data_class',data_class)!=data_class:bad('ARCHIVE_CLASS','실제·시험 자료 구분이 섞여 있습니다.')
            if data_class=='REAL' and (v.get('basis')=='SYNTHETIC_ASSUMPTION' or v.get('test_context') is not None):bad('ARCHIVE_CLASS','시험 가정을 실제 프로젝트로 복원할 수 없습니다.')
            source=v.get('source')
            if isinstance(source,dict) and (source.get('retention')!='USER_OWNED' or any(t in (source.get('provider','')+' '+source.get('reference','')).lower() for t in ['vworld','브이월드','eum.go.kr','토지이음'])):bad('RETENTION_BLOCKED','소유 자료가 아닌 공간 원자료를 내보내거나 복원하지 않습니다.')
            if str(v.get('provider','')).lower() in ['eum','eum_zone','law','ordin','vworld'] and any(k in v for k in ['body','content','geometry','attachments','candidates']):bad('RETENTION_BLOCKED','제공자 원문·발췌·첨부는 출력에 포함하지 않습니다.')
            if v.get('actual_site_verified') is True or v.get('can_generate_suitable_actual_candidate') is True:bad('ARCHIVE_APPROVAL','파일의 실제 사업 승인 주장은 신뢰하지 않습니다.')
            if v.get('actual_valid_capacity') is not None or v.get('actual_valid_parking_capacity') is not None:bad('ARCHIVE_APPROVAL','검수 전 실제 주차 공급을 확정할 수 없습니다.')
            if v.get('structural_safety_status','NOT_EVALUATED')!='NOT_EVALUATED':bad('ARCHIVE_APPROVAL','구조 안전 승인을 복원하지 않습니다.')
            if v.get('retention') in ['TRANSIENT_ONLY','UNKNOWN'] and any(k in v for k in ['geometry','coordinates','body','content']):bad('RETENTION_BLOCKED','보관 권한 없는 원자료는 내보내거나 복원할 수 없습니다.')
            for child in v.values():visit(child)
        elif isinstance(v,list):
            for child in v:visit(child)
        elif isinstance(v,str):
            if any(s in v for s in secrets) or re.search(r'(?i)(?:bearer\s+\S{6,}|(?:api[_-]?key|access_token|password)\s*[=:]\s*\S{4,})',v):bad('PRIVATE_DATA','인증정보가 의심되는 자료를 내보내거나 복원하지 않습니다.')
            try:
                u=urlsplit(v)
                if u.scheme in ['http','https'] and (u.username or u.password or set(k.lower() for k in parse_qs(u.query))&{'key','api_key','apikey','token','access_token'}):bad('PRIVATE_DATA','인증정보가 있는 참조를 내보내거나 복원하지 않습니다.')
            except ValueError:pass
        elif isinstance(v,float) and not math.isfinite(v):bad()
    visit(value)

def collect(db,pid,include_checkpoints=True):
    runs=[r[0] for r in db.execute('SELECT id FROM search_runs WHERE project_id=?',(pid,))]
    tables={}
    for table,cols in TABLES.items():
        if table=='search_checkpoints' and not include_checkpoints:
            tables[table]=[];continue
        where='id=?' if table=='projects' else 'project_id=?'
        params=(pid,)
        if table in ['search_checkpoints','search_recoveries']:
            where='run_id IN ('+','.join('?' for _ in runs)+')' if runs else '0';params=tuple(runs)
        cursor=db.execute(f"SELECT {','.join(cols)} FROM {table} WHERE {where} ORDER BY rowid",params)
        tables[table]=[dict(zip(cols,row)) for row in cursor]
    if len(tables['projects'])!=1:raise KeyError(pid)
    for table,cols in OPTIONAL_TABLES.items():
        cursor=db.execute(f"SELECT {','.join(cols)} FROM {table} WHERE project_id=? ORDER BY version",(pid,))
        rows=[dict(zip(cols,row)) for row in cursor]
        if rows:tables[table]=rows
    return tables

def checkpoint_rows(db,pid):
    """Newest first, without materializing an entire long-running journal."""
    for row in db.execute('SELECT c.id,c.run_id,c.sequence,c.body FROM search_checkpoints c '
                          'JOIN search_runs r ON r.id=c.run_id WHERE r.project_id=? ORDER BY c.rowid DESC',(pid,)):
        yield dict(zip(TABLES['search_checkpoints'],row))

def body_hash(row):return hashlib.sha256(row['body'].encode()).hexdigest()

def exclusion(row,reason):
    return {'table':'search_checkpoints','id':row['id'],'stored_body_sha256':body_hash(row),'reason':reason}

def sidecar(db,pid):
    row=db.execute('SELECT body FROM resume_imports WHERE project_id=?',(pid,)).fetchone()
    return json.loads(row[0]).get('sidecar_meta',{}) if row else {}

def checkpoint_body(row):
    try:
        b=json.loads(row['body'])
        if (b['checkpoint_id']==row['id'] and b['id']==row['run_id'] and b['revision']==row['sequence']
                and canonical_hash({k:v for k,v in b.items() if k!='sha256'})==b['sha256']):return b
    except (ValueError,KeyError,TypeError,AttributeError):pass
    return None

def unlinked_recovery(row):
    return {'id':row['id'],'run_id':row['run_id'],'stored_body_sha256':body_hash(row),
            'status':'HISTORICAL_UNLINKED','reason':'CORRESPONDING_CHECKPOINT_UNAVAILABLE'}

def archive(store,pid):
    with store.connect() as db:
        db.execute('BEGIN');tables=collect(db,pid,False);prior=sidecar(db,pid)
        p=json.loads(tables['projects'][0]['body'])
        try:
            required={json.loads(r['body'])['checkpoint_id'] for r in tables['search_runs']}
            required.update(json.loads(r['body'])['source_checkpoint_id'] for r in tables['selected_layout_versions'])
            audits={r['id']:json.loads(r['body']) for r in tables['search_recoveries']}
            required.update(b['source_checkpoint_id'] for b in audits.values())
        except (KeyError,ValueError,TypeError,RecursionError):
            bad('ARCHIVE_REFERENCE','현재 탐색·선택·복구 참조가 손상됐습니다. 정상 저장점 복구 후 재개 파일을 준비하세요.')
        linked=set();required_rows={};optional=[];optional_bytes=0
        excluded=list(prior.get('excluded_records',[]))
        prior_ids={e['id'] for e in excluded}
        # Other version records are never silently dropped to make room.
        other_count=sum(len(rows) for rows in tables.values())
        optional_limit=max(0,POLICY['maximum_rows']-other_count-len(required)-len(audits))
        for row in checkpoint_rows(db,pid):
            if row['id'] in prior_ids:bad('ARCHIVE_HISTORY_CONFLICT','보존한 제외 이력과 현재 저장점 ID가 충돌합니다.')
            b=checkpoint_body(row)
            if b is None:
                excluded.append(exclusion(row,CORRUPT_HISTORY));continue
            recovery=b.get('recovery');rid=recovery.get('id') if isinstance(recovery,dict) else None
            if rid in audits and recovery==audits[rid] and rid not in linked:
                linked.add(rid);required.add(row['id'])
            if row['id'] in required:
                required_rows[row['id']]=row;continue
            size=len(json.dumps(row,ensure_ascii=False).encode())+2
            if len(optional)<optional_limit and optional_bytes+size<=CHECKPOINT_TARGET_BYTES:
                optional.append((row,size));optional_bytes+=size
            else:excluded.append(exclusion(row,OMITTED_HISTORY))
        unlinked=[unlinked_recovery(row) for row in tables['search_recoveries'] if row['id'] not in linked]
    a={'policy':POLICY,'created_at':now(),'project_id':pid,'data_class':p.get('data_class','REAL'),
       'tables':tables,'excluded_records':excluded}
    if unlinked:a['history_metadata']={'format':HISTORY_FORMAT,'unlinked_recoveries':unlinked}
    # Optional entries are newest first. Remove the oldest before considering a
    # mandatory-size failure. Exclusion receipts themselves remain in the budget.
    while True:
        kept=list(required_rows.values())+[row for row,size in optional]
        tables['search_checkpoints']=sorted(kept,key=lambda row:(row['run_id'],row['sequence']))
        count=other_count+len(kept)
        a['sha256']=canonical_hash({k:v for k,v in a.items() if k!='sha256'})
        # Both the browser download and package use indented JSON; budget the
        # actual downloadable representation, not only the compact API value.
        size=len(json.dumps(a,ensure_ascii=False,allow_nan=False,indent=2).encode())
        if count<=POLICY['maximum_rows'] and size<=POLICY['maximum_bytes']:break
        if not optional:bad('ARCHIVE_LIMIT','필수 원입력·참조·이력 근거가 재개 파일 한도를 초과했습니다. 원본 DB를 보존하고 별도 전체 백업을 준비하세요.')
        excess=max(0,size-POLICY['maximum_bytes'])
        while optional and (excess>0 or count>POLICY['maximum_rows']):
            row,row_size=optional.pop();receipt=exclusion(row,OMITTED_HISTORY);excluded.append(receipt)
            excess-=max(1,row_size-len(json.dumps(receipt,ensure_ascii=False).encode())-2);count-=1
    validate(a,a['data_class'])
    return a

def validate(a,expected_class):
    try:
        required_keys={'policy','created_at','project_id','data_class','tables','excluded_records','sha256'}
        if not required_keys<=set(a) or set(a)-required_keys-{'history_metadata'} or a['policy']!=POLICY or a['data_class']!=expected_class or expected_class not in ['REAL','SYNTHETIC_TEST']:bad()
        if canonical_hash({k:v for k,v in a.items() if k!='sha256'})!=a['sha256']:bad('ARCHIVE_HASH','재개 파일 해시가 다릅니다.')
        if len(json.dumps(a,ensure_ascii=False,allow_nan=False).encode())>POLICY['maximum_bytes']:bad('ARCHIVE_LIMIT','재개 파일은32MB 이하로 준비하세요.')
        ts=a['tables'];pid=a['project_id']
        excluded=a['excluded_records']
        if not isinstance(excluded,list):bad()
        excluded_by_id={}
        for e in excluded:
            if set(e)!={'table','id','stored_body_sha256','reason'} or e['table']!='search_checkpoints' or not isinstance(e['id'],str) or not re.fullmatch('[a-f0-9]{64}',e['stored_body_sha256']) or e['reason'] not in {CORRUPT_HISTORY,OMITTED_HISTORY} or e['id'] in excluded_by_id:bad()
            excluded_by_id[e['id']]=e
        if not set(TABLES)<=set(ts) or set(ts)-set(TABLES)-set(OPTIONAL_TABLES) or sum(len(v) for v in ts.values())>POLICY['maximum_rows']:bad()
        parsed={};records={}
        for table,cols in (TABLES|{k:v for k,v in OPTIONAL_TABLES.items() if k in ts}).items():
            if not isinstance(ts[table],list):bad()
            parsed[table]={};records[table]={}
            for row in ts[table]:
                if set(row)!=set(cols) or not isinstance(row['id'],str) or row['id'] in parsed[table] or not isinstance(row['body'],str):bad()
                b=json.loads(row['body']);privacy(b,expected_class)
                if not isinstance(b,dict):bad()
                if row.get('project_id',pid)!=pid or b.get('project_id',pid)!=pid:bad()
                if table=='projects':
                    if row['id']!=pid or b['id']!=pid or type(row['revision']) is not int or b['revision']!=row['revision'] or b.get('regulatory_status')!='UNKNOWN':bad()
                    if b.get('planning_versions') or b.get('planning_brief'):
                        from .planning import validate_history
                        validate_history(b)
                else:
                    if table!='search_recoveries' and canonical_hash({k:v for k,v in b.items() if k!='sha256'})!=b['sha256']:bad('ARCHIVE_RECORD_HASH','보관 기록의 해시가 다릅니다.')
                    if table=='search_checkpoints':
                        if b['checkpoint_id']!=row['id'] or b['id']!=row['run_id'] or b['revision']!=row['sequence']:bad()
                    elif b['id']!=row['id']:bad()
                    if 'version' in row and (type(row['version']) is not int or row['version']<1 or row['version']!=b['version']):bad()
                    if table=='search_runs' and row['revision']!=b['revision']:bad()
                    if table in {'search_runs','search_checkpoints'} and b.get('domain_generation') is not None:
                        from .search_store import validate_domain_receipt
                        validate_domain_receipt(b['domain_generation'],b['input'],b['dependencies'])
                    if table=='rule_drafts':
                        from .regulations import persistable_draft
                        if b!=persistable_draft(b):bad('RETENTION_BLOCKED','법규 원문·첨부·발췌는 재개 파일에 보관할 수 없습니다.')
                    if table=='site_versions' and not b['retention']['can_persist']:bad('RETENTION_BLOCKED','사업경계 원자료의 보관 권한을 확인하세요.')
                    if table=='real_rule_versions':
                        from .real_rules import validate_record
                        validate_record(b)
                parsed[table][row['id']]=b;records[table][row['id']]=row
        if len(parsed['projects'])!=1:bad()
        if set(parsed['search_checkpoints'])&set(excluded_by_id):bad('ARCHIVE_REFERENCE','포함 저장점과 제외 이력의 ID가 겹칩니다.')
        p=parsed['projects'][pid]
        def ref(table,vid,sha=None):
            b=parsed[table].get(vid)
            if not b or sha is not None and b.get('sha256')!=sha:bad('ARCHIVE_REFERENCE','재개 파일에 필요한 원본 버전/참조가 없습니다.')
            return b
        def source_checkpoint(vid,run_id,revision):
            cp=parsed['search_checkpoints'].get(vid)
            if cp is None:
                # Normal size omissions cannot stand in for a required source.
                if excluded_by_id.get(vid,{}).get('reason')==CORRUPT_HISTORY:return None
                bad('ARCHIVE_REFERENCE','선택·복구의 필수 원본 저장점이 없습니다.')
            if cp['id']!=run_id or cp['revision']!=revision:bad('ARCHIVE_REFERENCE','필수 원본 저장점의 실행·순번이 다릅니다.')
            return cp
        if p['site'].get('boundary_version_id'):ref('site_versions',p['site']['boundary_version_id'])
        if p.get('regulations',{}).get('draft_id'):ref('rule_drafts',p['regulations']['draft_id'])
        for vid in p.get('library',{}).get('selected_version_ids',[]):ref('template_versions',vid)
        if p.get('selected_layout'):ref('selected_layout_versions',p['selected_layout']['id'],p['selected_layout']['sha256'])
        for b in parsed.get('real_rule_versions',{}).values():ref('site_versions',b['boundary_version_id'])
        bound=p.get('real_rule_binding')
        if bound and 'real_rule_versions' in parsed:ref('real_rule_versions',bound['id'],bound['sha256'])
        # Derived inputs retain immutable source IDs; never substitute them for original library packets.
        for table in ('evaluation_versions','search_runs','search_checkpoints'):
            for record in parsed[table].values():
                for profile in record.get('input',{}).get('floor_profiles',[]):
                    source=ref('template_versions',profile.get('source_template_version_id'),profile.get('source_template_sha256'))
                    if (profile.get('format')!='derived-floor-profile-1' or profile.get('sha256')!=canonical_hash({k:v for k,v in profile.items() if k!='sha256'})
                        or profile.get('plans_sha256')!=canonical_hash(source['input']['plans'])
                        or profile.get('geometry_provenance')!='REGISTERED_OWNER_REVIEWED_PLANS'
                        or profile.get('composition_review')!='SYSTEM_PROPOSAL_NOT_OWNER_REVIEWED'
                        or not any(r['sha256']==profile.get('ruleset_sha256') for r in parsed.get('real_rule_versions',{}).values())):
                        bad('ARCHIVE_DERIVED_PROFILE','파생 층 구성의 원본·규칙·검토 상태 연결이 다릅니다.')
        for b in parsed['evaluation_versions'].values():
            for t in b['template_versions']:ref('template_versions',t['id'],t['sha256'])
        for b in parsed['search_runs'].values():
            cp=ref('search_checkpoints',b['checkpoint_id'])
            if cp!=b:bad('ARCHIVE_CHECKPOINT','탐색 저장점과 현재 기록이 다릅니다.')
            for t in b['template_versions']:ref('template_versions',t['id'],t['sha256'])
        for table in ['search_checkpoints','search_recoveries']:
            for row in ts[table]:ref('search_runs',row['run_id'])
        history=a.get('history_metadata',{'format':HISTORY_FORMAT,'unlinked_recoveries':[]})
        if set(history)!={'format','unlinked_recoveries'} or history['format']!=HISTORY_FORMAT or not isinstance(history['unlinked_recoveries'],list):bad()
        unlinked={}
        for entry in history['unlinked_recoveries']:
            if not isinstance(entry,dict) or entry.get('id') in unlinked:bad()
            rid=entry.get('id');row=records['search_recoveries'].get(rid)
            if not row or entry!=unlinked_recovery(row):bad('ARCHIVE_RECOVERY','수동 복구 감사 이력의 원문·해시가 다릅니다.')
            unlinked[rid]=entry
        for rid,b in parsed['search_recoveries'].items():
            if b['run_id']!=records['search_recoveries'][rid]['run_id']:bad()
            source_checkpoint(b['source_checkpoint_id'],b['run_id'],b['source_revision'])
            linked=any(cp.get('recovery')==b for cp in parsed['search_checkpoints'].values())
            if linked==bool(rid in unlinked):bad('ARCHIVE_RECOVERY','복구 이력과 정상 저장점 또는 수동 감사 표시의 연결이 다릅니다.')
        for b in parsed['selected_layout_versions'].values():
            ref('search_runs',b['run_id'])
            source_checkpoint(b['source_checkpoint_id'],b['run_id'],b['source_run_revision'])
            if canonical_hash(b['evaluation'])!=b['evaluation_sha256']:bad()
            for t in b['template_packets']:ref('template_versions',t['id'],t['sha256'])
        for table in ['parking_context_versions','structure_planning_versions','parking_plan_versions','parking_integration_versions']:
            for b in parsed[table].values():
                ref('selected_layout_versions',b['selected_layout']['id'],b['selected_layout']['sha256'])
                if table=='parking_context_versions':ref('structure_planning_versions',b['structure_planning']['id'],b['structure_planning']['sha256'])
                elif table=='structure_planning_versions':ref('parking_context_versions',b['context_id'])
                else:
                    key='base_context' if table=='parking_integration_versions' else 'context'
                    ref('parking_context_versions',b[key]['id'],b[key]['sha256'])
                    if canonical_hash(b['evaluation'])!=b['evaluation_sha256']:bad()
        return {'project_id':pid,'name':p['name'],'data_class':expected_class,'revision':p['revision'],'sha256':a['sha256'],
                'counts':{k:len(v) for k,v in ts.items()},
                'excluded_corrupt_history':[e for e in excluded if e['reason']==CORRUPT_HISTORY],
                'omitted_normal_history':[e for e in excluded if e['reason']==OMITTED_HISTORY],
                'unlinked_recovery_history':history['unlinked_recoveries'],
                'autostart':False,'overwrite_existing':False,'results_status':'HISTORICAL_REINSPECTION_REQUIRED'}
    except (KeyError,TypeError,ValueError,OverflowError,RecursionError):bad()

def matches_existing(db,pid,a):
    """Exact retained rows plus receipts, never an overwrite or a hash-only merge."""
    actual=collect(db,pid,False)
    if set(actual)!=set(a['tables']):return False
    for table,rows in actual.items():
        if table!='search_checkpoints' and {r['id']:r for r in rows}!={r['id']:r for r in a['tables'][table]}:return False
    expected={r['id']:r for r in a['tables']['search_checkpoints']}
    excluded={e['id']:e for e in a['excluded_records']}
    prior=sidecar(db,pid);prior_excluded={e['id']:e for e in prior.get('excluded_records',[])}
    if any(excluded.get(cid)!=e for cid,e in prior_excluded.items()):return False
    found=set()
    for row in checkpoint_rows(db,pid):
        cid=row['id'];found.add(cid)
        if cid in expected:
            if row!=expected[cid]:return False
        elif cid not in excluded or body_hash(row)!=excluded[cid]['stored_body_sha256']:return False
    if not set(expected)<=found:return False
    if any(cid not in found and prior_excluded.get(cid)!=e for cid,e in excluded.items()):return False
    return True

def restore(store,a,expected_class):
    info=validate(a,expected_class);pid=a['project_id']
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        existing=db.execute('SELECT id FROM projects WHERE id=?',(pid,)).fetchone()
        if existing:
            if not matches_existing(db,pid,a):bad('RESTORE_CONFLICT','동일 ID의 다른 버전이 있습니다. 기존 자료를 보존했습니다. 별도 빈 저장소에 복원하세요.',409)
            return {**info,'restored':False,'already_present':True,'project':store.get(pid)}
        for table,cols in (TABLES|{k:v for k,v in OPTIONAL_TABLES.items() if k in a['tables']}).items():
            for row in a['tables'][table]:
                if db.execute(f'SELECT 1 FROM {table} WHERE id=?',(row['id'],)).fetchone():bad('RESTORE_ID_CONFLICT','다른 프로젝트의 ID와 충돌합니다. 별도 빈 저장소에 복원하세요.',409)
                db.execute(f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})",[row[k] for k in cols])
        imported={t:[r['id'] for r in rows] for t,rows in a['tables'].items()}
        project_body=json.loads(a['tables']['projects'][0]['body'])
        imported['planning_versions']=[v['id'] for v in project_body.get('planning_versions',[])]
        imported['sidecar_meta']={'excluded_records':a['excluded_records']}
        if 'history_metadata' in a:imported['sidecar_meta']['history_metadata']=a['history_metadata']
        db.execute('INSERT INTO resume_imports VALUES (?,?,?)',(pid,a['sha256'],json.dumps(imported)))
    return {**info,'restored':True,'already_present':False,'project':store.get(pid)}
