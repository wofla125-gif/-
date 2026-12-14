"""Local durable parking comparisons; no background loop or imported execution state.

Sealed inputs and append-only checkpoints retain the finite enumeration. A fenced
lease keeps concurrent requests from committing the same cursor. Only a fresh
generator/evaluator response can be chosen; these summaries never save a plan.
"""
import json
import hashlib
import time
from typing import Literal
from uuid import uuid4

from pydantic import Field
from pydantic import ValidationError

from .models import StrictInput
from .geometry import canonical_hash, GeometryError
from .parking import POLICY as PARKING_POLICY
from .parking_models import GenerateInput
from .parking_explore import DomainInput, ExploreInput, domain_for, variant_for, explore, rank
from .worker_store import now

POLICY = 'parking-comparison-resume-1'
LEASE_SECONDS = 300
MAX_RUNS = 200  # Storage protection, never a successful optimization stop.


class StartInput(DomainInput):
    expected_revision: int = Field(ge=1, strict=True)


class StepInput(StrictInput):
    expected_control_revision: int = Field(ge=1, strict=True)
    limit: int = Field(default=2, ge=1, le=3, strict=True)


class ControlInput(StrictInput):
    expected_control_revision: int = Field(ge=1, strict=True)
    action: Literal['PAUSE', 'RESUME', 'CANCEL', 'RECOVER']


def fail(code, message, status=409):
    raise GeometryError('PARKING_COMPARISON_'+code, message, status)


def initialize(store):
    with store.connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS parking_comparison_runs (id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id), body TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS parking_comparison_checkpoints (id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES parking_comparison_runs(id), sequence INTEGER NOT NULL, body TEXT NOT NULL, UNIQUE(run_id,sequence))')
        db.execute('CREATE TABLE IF NOT EXISTS parking_comparison_control (run_id TEXT PRIMARY KEY REFERENCES parking_comparison_runs(id), checkpoint_id TEXT NOT NULL, status TEXT NOT NULL, revision INTEGER NOT NULL, fence INTEGER NOT NULL, lease_token TEXT, lease_until REAL)')
        for table in ['parking_comparison_runs', 'parking_comparison_checkpoints']:
            for action in ['UPDATE', 'DELETE']:
                db.execute(f"CREATE TRIGGER IF NOT EXISTS {table}_immutable_{action.lower()} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'Immutable parking comparison'); END")


def seal(record):
    record['sha256'] = canonical_hash(record)
    return record


def checked(raw):
    try:
        value = json.loads(raw)
        assert isinstance(value,dict) and canonical_hash({k:v for k,v in value.items() if k!='sha256'}) == value['sha256']
        return value
    except (ValueError, KeyError, TypeError, AssertionError):
        fail('CORRUPT','주차 비교 저장점이 손상됐습니다. 원본을 보존하고 정상 저장점 복구를 실행하세요.',503)


def read_run(store, pid, rid):
    store.get(pid)
    with store.connect() as db:
        row=db.execute('SELECT body FROM parking_comparison_runs WHERE project_id=? AND id=?',(pid,rid)).fetchone()
    if not row:raise KeyError(rid)
    run=checked(row[0])
    try:
        assert run['id']==rid and run['project_id']==pid and run['policy']==POLICY
        data=DomainInput(**run['input'])
        assert canonical_hash(run['domain'])==run['domain_sha256'] and run['domain']==domain_for({'selected_layout':run['selected_layout']},data)
    except (KeyError, TypeError, AssertionError, ValidationError):
        fail('CORRUPT','주차 비교 원입력·소속·탐색 범위를 확인할 수 없습니다.',503)
    return run


def control_row(db, rid):
    row=db.execute('SELECT checkpoint_id,status,revision,fence,lease_token,lease_until FROM parking_comparison_control WHERE run_id=?',(rid,)).fetchone()
    if not row:fail('CORRUPT','주차 비교 제어 기록이 없습니다.',503)
    return dict(zip(['checkpoint_id','status','revision','fence','lease_token','lease_until'],row))


def checkpoint_rows(db, run):
    return db.execute('SELECT id,sequence,body FROM parking_comparison_checkpoints WHERE run_id=? ORDER BY sequence',(run['id'],)).fetchall()


def scan(run, rows):
    """Return validated branches; descendants of damaged checkpoints stay excluded."""
    valid={}; rejected=[]; total=len(run['domain']['x_offsets_m'])*len(run['domain']['count_deltas'])
    for cid,sequence,raw in rows:
        try:
            cp=checked(raw)
            assert cp['id']==cid and cp['sequence']==sequence and cp['run_id']==run['id'] and cp['run_sha256']==run['sha256']
            assert type(cp['cursor']) is int and 0<=cp['cursor']<=total
            assert len(cp['results'])==cp['cursor']
            parent=valid.get(cp['parent_id'])
            if cp['parent_id'] is None:
                assert sequence==0 and cp['cursor']==0 and cp['parent_sha256'] is None
            else:
                assert parent is not None and parent['sha256']==cp['parent_sha256'] and parent['sequence']<sequence
                assert cp['results'][:parent['cursor']]==parent['results'] and cp['cursor']>=parent['cursor']
            for index,item in enumerate(cp['results']):
                assert all(item[k]==v for k,v in variant_for(run['domain'],index).items())
                assert item['status'] in ['EVALUATED','EXCLUDED_INPUT']
                if item['status']=='EVALUATED':
                    assert item['summary']['ledger']['actual_valid_capacity'] is None
                    assert item['summary']['statutory_status']=='UNKNOWN'
                    assert item['summary']['structural_safety_status']=='NOT_EVALUATED'
            valid[cid]=cp
        except (GeometryError, ValueError, KeyError, TypeError, AssertionError):
            rejected.append({'id':cid,'sequence':sequence,'raw_sha256':hashlib.sha256(raw.encode('utf-8')).hexdigest()})
    return valid,rejected


def dependencies(store,pid,run):
    c,_=store._context(pid,run['input']['context_id'],run['input']['context_sha256'])
    if c['selected_layout']!=run['selected_layout'] or run['parking_policy']!=PARKING_POLICY:
        fail('STALE','고정 지상·지하 입력·검사 정책이 바뀌었습니다. 새 비교를 만드세요.')
    return c


def view(store,pid,rid):
    run=read_run(store,pid,rid)
    with store.connect() as db:
        control=control_row(db,rid); valid,rejected=scan(run,checkpoint_rows(db,run))
    cp=valid.get(control['checkpoint_id'])
    is_current=True; reason=None
    try:dependencies(store,pid,run)
    except GeometryError as exc:
        if exc.status>=500:raise
        is_current=False; reason=exc.message
    corrupt=cp is None
    candidates=[r for r in cp['results'] if r['status']=='EVALUATED' and r['summary']['classification']!='EXCLUDED_RAMP_FAILURE'] if cp else []
    best=min(candidates,key=rank,default=None)
    remaining=max(0,(control['lease_until'] or 0)-time.time())
    return {'run':run,'checkpoint':cp,'control':{k:control[k] for k in ['status','revision']},
            'working':bool(control['lease_token'] and remaining>0),'lease_expires_in_seconds':round(remaining,1),
            'is_current':is_current,'stale_reason':reason,'recovery_required':corrupt,'excluded_checkpoints':rejected,
            'total_variants':len(run['domain']['x_offsets_m'])*len(run['domain']['count_deltas']),
            'best_index':best['index'] if best else None,'global_optimality_proven':False,
            'ground_layout_mutated':False,'actual_valid_capacity':None,
            'resume_scope':'같은 로컬 DB의 비교 저장점. 탭 종료 뒤에는 진행 중인 묶음까지만 저장하며 별도 상주 탐색은 하지 않습니다.',
            'export_resume_policy':'COMPARISON_JOURNAL_LOCAL_ONLY; EXPLICITLY_SAVED_PLANS_USE_EXISTING_ARCHIVE'}


def start(store,pid,data):
    project=store.get(pid)
    if project['revision']!=data.expected_revision:fail('REVISION','프로젝트를 다시 열어 현재 입력을 확인하세요.')
    raw=data.model_dump(mode='json',exclude={'expected_revision'})
    domain_data=DomainInput(**raw)
    c,_=store._context(pid,data.context_id,data.context_sha256)
    domain=domain_for(c,domain_data)
    run=seal({'id':str(uuid4()),'project_id':pid,'created_at':now(),'policy':POLICY,'parking_policy':PARKING_POLICY,
              'selected_layout':c['selected_layout'],'input':raw,'domain':domain,'domain_sha256':canonical_hash(domain)})
    cp=seal({'id':str(uuid4()),'run_id':run['id'],'run_sha256':run['sha256'],'sequence':0,'created_at':now(),
             'parent_id':None,'parent_sha256':None,'cursor':0,'results':[],'recovery':None})
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute('SELECT revision FROM projects WHERE id=?',(pid,)).fetchone()[0]!=data.expected_revision:fail('REVISION','프로젝트 입력이 바뀌었습니다.')
        if db.execute('SELECT COUNT(*) FROM parking_comparison_runs WHERE project_id=?',(pid,)).fetchone()[0]>=MAX_RUNS:
            fail('STORAGE_LIMIT','비교 이력 저장 한도입니다. 성공 종료가 아니며 보관 정책 검토가 필요합니다.',503)
        db.execute('INSERT INTO parking_comparison_runs VALUES (?,?,?)',(run['id'],pid,json.dumps(run,ensure_ascii=False,allow_nan=False)))
        db.execute('INSERT INTO parking_comparison_checkpoints VALUES (?,?,?,?)',(cp['id'],run['id'],0,json.dumps(cp,ensure_ascii=False,allow_nan=False)))
        db.execute('INSERT INTO parking_comparison_control VALUES (?,?,?,?,?,?,?)',(run['id'],cp['id'],'READY',1,0,None,None))
    return view(store,pid,run['id'])


def listing(store,pid):
    store.get(pid)
    with store.connect() as db:
        ids=[r[0] for r in db.execute('SELECT id FROM parking_comparison_runs WHERE project_id=? ORDER BY rowid DESC',(pid,))]
    rows=[]
    for rid in ids:
        try:
            v=view(store,pid,rid)
            rows.append({'id':rid,'created_at':v['run']['created_at'],'context_id':v['run']['input']['context_id'],
                         'status':v['control']['status'],'is_current':v['is_current'],'recovery_required':v['recovery_required'],
                         'cursor':v['checkpoint']['cursor'] if v['checkpoint'] else None,'total_variants':v['total_variants']})
        except GeometryError as exc:
            if exc.code!='PARKING_COMPARISON_CORRUPT':raise
            rows.append({'id':rid,'status':'CORRUPT','is_current':False,'recovery_required':True,'cursor':None,'total_variants':None})
    return rows


def _current_in_transaction(store, db, pid, run, revision):
    # Geometry is checked outside the write lock; the revision guards that check.
    row=db.execute('SELECT revision FROM projects WHERE id=?',(pid,)).fetchone()
    if not row or row[0]!=revision:fail('INPUT_CHANGED','검사 중 프로젝트 입력이 바뀌었습니다. 다시 조회하세요.')


def step(store,pid,rid,data):
    run=read_run(store,pid,rid)
    project_revision=store.get(pid)['revision']
    dependencies(store,pid,run)
    token=str(uuid4())
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE'); _current_in_transaction(store,db,pid,run,project_revision)
        control=control_row(db,rid)
        if control['revision']!=data.expected_control_revision:fail('REVISION','다른 창에서 비교 상태를 바꿨습니다. 비교 이력을 다시 여세요.')
        if control['status']!='READY':fail('NOT_READY','일시정지한 비교는 이어 비교를 선택하고, 취소/종료한 비교는 새 범위로 시작하세요.')
        if control['lease_token'] and control['lease_until']>time.time():fail('BUSY','다른 요청이 현재 묶음을 검사 중입니다. 저장 후 다시 조회하세요.',423)
        valid,_=scan(run,checkpoint_rows(db,run)); cp=valid.get(control['checkpoint_id'])
        if cp is None:fail('CORRUPT','정상 저장점 복구가 필요합니다.',503)
        fence=control['fence']+1
        db.execute('UPDATE parking_comparison_control SET revision=revision+1,fence=?,lease_token=?,lease_until=? WHERE run_id=?',
                   (fence,token,time.time()+LEASE_SECONDS,rid))
    try:
        result=explore(store,pid,ExploreInput(**run['input'],cursor=cp['cursor'],limit=data.limit,expected_domain_sha256=run['domain_sha256']))
        dependencies(store,pid,run)
        # The revision must be sampled before the final dependency check.
        project_revision=store.get(pid)['revision']; dependencies(store,pid,run)
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE'); _current_in_transaction(store,db,pid,run,project_revision)
            active=control_row(db,rid)
            if active['lease_token']!=token or active['fence']!=fence or active['lease_until']<=time.time():
                fail('LEASE_LOST','검사 소유권이 바뀌었습니다. 마지막 저장점에서 이어 비교하세요.')
            if active['checkpoint_id']!=cp['id'] or active['status'] not in ['READY','PAUSED']:
                fail('LEASE_LOST','비교가 취소되거나 저장점이 바뀌었습니다.')
            sequence=db.execute('SELECT MAX(sequence)+1 FROM parking_comparison_checkpoints WHERE run_id=?',(rid,)).fetchone()[0]
            saved=seal({'id':str(uuid4()),'run_id':rid,'run_sha256':run['sha256'],'sequence':sequence,'created_at':now(),
                        'parent_id':cp['id'],'parent_sha256':cp['sha256'],'cursor':cp['cursor']+len(result['results']),
                        'results':cp['results']+result['results'],'recovery':None})
            db.execute('INSERT INTO parking_comparison_checkpoints VALUES (?,?,?,?)',(saved['id'],rid,sequence,json.dumps(saved,ensure_ascii=False,allow_nan=False)))
            status='EXHAUSTED' if result['domain_exhausted'] else active['status']
            db.execute('UPDATE parking_comparison_control SET checkpoint_id=?,status=?,revision=revision+1,lease_token=NULL,lease_until=NULL WHERE run_id=?',(saved['id'],status,rid))
    except Exception:
        with store.connect() as db:
            db.execute('UPDATE parking_comparison_control SET revision=revision+1,lease_token=NULL,lease_until=NULL WHERE run_id=? AND lease_token=? AND fence=?',(rid,token,fence))
        raise
    return view(store,pid,rid)


def command(store,pid,rid,data):
    run=read_run(store,pid,rid)
    project_revision=store.get(pid)['revision']
    if data.action in ['RESUME','RECOVER']:dependencies(store,pid,run)
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE'); _current_in_transaction(store,db,pid,run,project_revision)
        control=control_row(db,rid)
        if control['revision']!=data.expected_control_revision:fail('REVISION','비교 상태가 바뀌었습니다. 다시 조회하세요.')
        if data.action=='RECOVER':
            if control['status']=='CANCELLED':fail('TERMINAL','취소한 비교는 다시 실행하지 않습니다. 새 비교를 만드세요.')
            if control['lease_token'] and control['lease_until']>time.time():fail('BUSY','진행 중인 검사가 끝나거나 만료된 후 복구하세요.',423)
            valid,rejected=scan(run,checkpoint_rows(db,run))
            if control['checkpoint_id'] in valid:fail('RECOVERY_NOT_NEEDED','현재 저장점은 정상입니다.')
            if not valid:fail('NO_RECOVERY','정상 저장점이 없습니다. 원본을 보존하고 새 비교를 만드세요.',503)
            base=max(valid.values(),key=lambda x:x['sequence'])
            sequence=db.execute('SELECT MAX(sequence)+1 FROM parking_comparison_checkpoints WHERE run_id=?',(rid,)).fetchone()[0]
            cp=seal({'id':str(uuid4()),'run_id':rid,'run_sha256':run['sha256'],'sequence':sequence,'created_at':now(),
                     'parent_id':base['id'],'parent_sha256':base['sha256'],'cursor':base['cursor'],'results':base['results'],
                     'recovery':{'excluded_checkpoints':rejected,'recovered_from_id':base['id']}})
            db.execute('INSERT INTO parking_comparison_checkpoints VALUES (?,?,?,?)',(cp['id'],rid,sequence,json.dumps(cp,ensure_ascii=False,allow_nan=False)))
            total=len(run['domain']['x_offsets_m'])*len(run['domain']['count_deltas'])
            db.execute('UPDATE parking_comparison_control SET checkpoint_id=?,status=?,revision=revision+1,fence=fence+1,lease_token=NULL,lease_until=NULL WHERE run_id=?',
                       (cp['id'],'EXHAUSTED' if cp['cursor']==total else 'PAUSED',rid))
        else:
            if control['status'] in ['CANCELLED','EXHAUSTED'] and data.action!='CANCEL':fail('TERMINAL','종료된 비교는 새 범위로 시작하세요.')
            status={'PAUSE':'PAUSED','RESUME':'READY','CANCEL':'CANCELLED'}[data.action]
            if data.action=='CANCEL':
                db.execute('UPDATE parking_comparison_control SET status=?,revision=revision+1,fence=fence+1,lease_token=NULL,lease_until=NULL WHERE run_id=?',(status,rid))
            else:
                db.execute('UPDATE parking_comparison_control SET status=?,revision=revision+1 WHERE run_id=?',(status,rid))
    return view(store,pid,rid)


def reinspect(store,pid,rid,index):
    current=view(store,pid,rid)
    if not current['is_current'] or current['recovery_required']:fail('STALE','현재 조건의 정상 저장점에서 대안을 선택하세요.')
    cp=current['checkpoint']
    if not 0<=index<len(cp['results']):fail('INDEX','검사한 대안 번호를 확인하세요.',422)
    row=cp['results'][index]
    if row['status']!='EVALUATED':fail('EXCLUDED','입력 범위를 벗어난 대안은 선택할 수 없습니다.',422)
    data=GenerateInput(context_id=current['run']['input']['context_id'],context_sha256=current['run']['input']['context_sha256'],rows=row['rows'])
    response=store.generate_parking(pid,data)
    dependencies(store,pid,current['run'])
    response.update(comparison_run_id=rid,comparison_index=index,source_checkpoint_sha256=cp['sha256'],saved_plan=False)
    return response
