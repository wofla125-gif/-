"""P07 durable jobs, fenced single-worker commits, recovery and immutable selections."""
import copy
import json
import shutil
import time
from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field
from shapely import affinity
from shapely.geometry import shape, mapping, Point

from .search_store import SearchStore
from .store import ConflictError
from .geometry import GeometryError, canonical_hash
from .evaluation import dependencies
from .layout_search import public_run

POLICY={'version':'layout-worker-1','max_workers':1,'lease_seconds':15,'heartbeat_seconds':2,
        'attempts_per_chunk':1,'max_chunk_seconds':30,'max_worker_memory_mb':512,
        'max_run_checkpoint_bytes':128*1024*1024,'max_database_bytes':1024*1024*1024,
        'min_disk_free_bytes':100*1024*1024,'max_restarts_without_progress':3}
TERMINAL={'CANCELLED','OPTIMUM_PROVEN_DISCRETE','INFEASIBLE_PROVEN_DISCRETE','EXHAUSTED_CONDITIONAL'}


class JobCommand(BaseModel):
    model_config=ConfigDict(extra='forbid')
    expected_job_revision:int=Field(ge=0)
    action:Literal['START','PAUSE','CANCEL','RECOVER']


class SelectCandidate(BaseModel):
    model_config=ConfigDict(extra='forbid')
    expected_revision:int=Field(ge=1)
    name:str=Field(min_length=1,max_length=120)
    acknowledge_conditional:bool=False


def now():return datetime.now(timezone.utc).isoformat()


class WorkerStore(SearchStore):
    def __init__(self,path):
        super().__init__(path)
        self.worker_claim=None
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS search_jobs (run_id TEXT PRIMARY KEY REFERENCES search_runs(id), revision INTEGER NOT NULL, desired TEXT NOT NULL, owner TEXT, fence INTEGER NOT NULL, lease_until REAL NOT NULL, heartbeat REAL, failures INTEGER NOT NULL, reason TEXT, updated_at TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS search_recoveries (id TEXT PRIMARY KEY, run_id TEXT NOT NULL, body TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS selected_layout_versions (id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id), version INTEGER NOT NULL, body TEXT NOT NULL, UNIQUE(project_id,version))')
            for table in ['search_recoveries','selected_layout_versions']:
                for action in ['UPDATE','DELETE']:
                    db.execute(f"CREATE TRIGGER IF NOT EXISTS {table}_immutable_{action.lower()} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'Immutable P07 record'); END")

    def _assert_search_writer(self,db,run_id):
        row=db.execute('SELECT desired,owner,fence,lease_until FROM search_jobs WHERE run_id=?',(run_id,)).fetchone()
        if self.worker_claim:
            rid,owner,fence=self.worker_claim
            if rid!=run_id or not row or row[0]!='RUN' or row[1]!=owner or row[2]!=fence or row[3]<=time.time():
                raise GeometryError('WORKER_FENCED','워커 소유권이 종료되어 계산 결과를 반영하지 않았습니다.',409)
        elif row and row[0]=='RUN':
            raise GeometryError('WORKER_ACTIVE','백그라운드 실행을 먼저 일시정지하세요.',409)

    def get_job(self,project_id,run_id):
        # Check ownership even when head is damaged so recovery controls remain available.
        with self.connect() as db:
            if not db.execute('SELECT 1 FROM search_runs WHERE id=? AND project_id=?',(run_id,project_id)).fetchone():raise KeyError(run_id)
            row=db.execute('SELECT revision,desired,owner,fence,lease_until,heartbeat,failures,reason,updated_at FROM search_jobs WHERE run_id=?',(run_id,)).fetchone()
        if not row:return {'revision':0,'desired':'PAUSE','status':'NOT_STARTED','policy':POLICY}
        rev,desired,owner,fence,expires,heartbeat,failures,reason,updated=row
        return {'revision':rev,'desired':desired,'status':'RUNNING' if desired=='RUN' and owner and expires>time.time() else 'QUEUED' if desired=='RUN' else desired,
                'heartbeat':heartbeat,'lease_until':expires,'failures_without_progress':failures,'reason':reason,'updated_at':updated,'policy':POLICY}

    def get_search(self,project_id,run_id):
        try:return super().get_search(project_id,run_id)
        except GeometryError as e:
            if e.code!='SEARCH_CHECKPOINT_CORRUPT':raise
            with self.connect() as db:revision=db.execute('SELECT revision FROM search_runs WHERE id=? AND project_id=?',(run_id,project_id)).fetchone()[0]
            return {'id':run_id,'revision':revision,'name':'손상 저장점 · 복구 필요','input':{},'data_class':self.get(project_id)['data_class'],
                    'is_current':False,'corrupt':True,'state':{'status':'RECOVERABLE_ERROR','attempts':None,'evaluations':None,
                    'archives':{'verified':[],'conditional':[]},'failed_by_rule':{},'proof':None,'model_scope':{'combinatorial_upper_units':None}}}

    def search_runs(self,project_id):
        self.get(project_id)
        with self.connect() as db:ids=[r[0] for r in db.execute('SELECT id FROM search_runs WHERE project_id=? ORDER BY rowid DESC',(project_id,))]
        return [self.get_search(project_id,i) for i in ids]

    def _write_head(self,db,run,revision):
        run['revision']=revision;run['updated_at']=now();body=self._seal(run)
        db.execute('UPDATE search_runs SET revision=?,body=? WHERE id=?',(revision,body,run['id']))
        db.execute('INSERT INTO search_checkpoints VALUES (?,?,?,?)',(run['checkpoint_id'],run['id'],revision,body))

    def recover_search(self,project_id,run_id):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            head=db.execute('SELECT revision,body FROM search_runs WHERE id=? AND project_id=?',(run_id,project_id)).fetchone()
            if head is None:raise KeyError(run_id)
            job=db.execute('SELECT desired,lease_until FROM search_jobs WHERE run_id=?',(run_id,)).fetchone()
            if job and job[0]=='RUN':raise GeometryError('WORKER_ACTIVE','실행 중인 워커를 먼저 일시정지하세요.',409)
            rows=db.execute('SELECT id,sequence,body FROM search_checkpoints WHERE run_id=? ORDER BY sequence DESC',(run_id,)).fetchall()
            valid=None;skipped=[]
            for cid,seq,body in rows:
                try:
                    r=json.loads(body)
                    if (r['id']==run_id and r['project_id']==project_id and r['checkpoint_id']==cid and r['revision']==seq
                            and canonical_hash({k:v for k,v in r.items() if k!='sha256'})==r['sha256']):
                        valid=r;break
                except (KeyError,ValueError,TypeError):pass
                skipped.append(cid)
            if valid is None:raise GeometryError('NO_VALID_CHECKPOINT','정상 저장점이 없습니다. 원본 DB를 보존하고 별도 복원이 필요합니다.',503)
            audit={'id':str(uuid4()),'run_id':run_id,'created_at':now(),'source_checkpoint_id':valid['checkpoint_id'],
                   'source_revision':valid['revision'],'damaged_head_sha256':canonical_hash(head[1]),'skipped_checkpoint_ids':skipped}
            restored=copy.deepcopy(valid);restored['recovery']=audit
            if restored['state']['status'] not in TERMINAL:restored['state']['status']='PAUSED_BY_USER'
            revision=max(head[0],rows[0][1])+1
            self._write_head(db,restored,revision)
            db.execute('INSERT INTO search_recoveries VALUES (?,?,?)',(audit['id'],run_id,json.dumps(audit,ensure_ascii=False)))
        return self.get_search(project_id,run_id)

    def command_job(self,project_id,run_id,data):
        if data.action=='RECOVER':
            # Fence first; recovery never resumes implicitly.
            self.command_job(project_id,run_id,JobCommand(expected_job_revision=data.expected_job_revision,action='PAUSE'))
            self.recover_search(project_id,run_id)
            return self.get_job(project_id,run_id)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            head=db.execute('SELECT revision,body FROM search_runs WHERE id=? AND project_id=?',(run_id,project_id)).fetchone()
            if head is None:raise KeyError(run_id)
            row=db.execute('SELECT revision,fence FROM search_jobs WHERE run_id=?',(run_id,)).fetchone()
            revision,fence=row if row else (0,0)
            if revision!=data.expected_job_revision:raise ConflictError()
            try:
                run=json.loads(head[1]);valid=canonical_hash({k:v for k,v in run.items() if k!='sha256'})==run['sha256']
                cp=db.execute('SELECT body FROM search_checkpoints WHERE id=?',(run['checkpoint_id'],)).fetchone()
                valid=valid and run['revision']==head[0] and cp and cp[0]==head[1]
            except (ValueError,KeyError,TypeError):valid=False
            if data.action=='START':
                if not valid:raise GeometryError('SEARCH_CHECKPOINT_CORRUPT','저장점을 복구한 뒤 재개하세요.',503)
                p=self.upgrade(json.loads(db.execute('SELECT body FROM projects WHERE id=?',(project_id,)).fetchone()[0]))
                if not public_run(run,p)['is_current']:raise GeometryError('STALE_SEARCH_INPUT','입력 변경은 새 실행으로 시작하세요.',409)
                if run['state']['status'] in TERMINAL:raise GeometryError('SEARCH_STATE','종료한 실행은 새로 생성하세요.',409)
            desired={'START':'RUN','PAUSE':'PAUSE','CANCEL':'CANCEL'}[data.action]
            if valid and run['state']['status'] not in TERMINAL:
                run['state']['status']={'START':'PAUSED_RESOURCE','PAUSE':'PAUSED_BY_USER','CANCEL':'CANCELLED'}[data.action]
                self._write_head(db,run,head[0]+1)
            db.execute('INSERT INTO search_jobs VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(run_id) DO UPDATE SET revision=excluded.revision,desired=excluded.desired,owner=NULL,fence=excluded.fence,lease_until=0,heartbeat=NULL,failures=0,reason=NULL,updated_at=excluded.updated_at',
                       (run_id,revision+1,desired,None,fence+1,0,None,0,None,now()))
        return self.get_job(project_id,run_id)

    def claim_job(self,run_id,owner):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE');t=time.time()
            row=db.execute('SELECT desired,lease_until,fence,failures FROM search_jobs WHERE run_id=?',(run_id,)).fetchone()
            if not row or row[0]!='RUN' or row[1]>t:return None
            if db.execute("SELECT 1 FROM search_jobs WHERE desired='RUN' AND lease_until>? AND run_id<>?",(t,run_id)).fetchone():return None
            if row[3]>=POLICY['max_restarts_without_progress']:
                db.execute("UPDATE search_jobs SET desired='PAUSE',reason='REPEATED_WORKER_FAILURE',revision=revision+1,updated_at=? WHERE run_id=?",(now(),run_id));return None
            fence=row[2]+1
            db.execute('UPDATE search_jobs SET owner=?,fence=?,lease_until=?,heartbeat=?,failures=failures+1,updated_at=? WHERE run_id=?',(owner,fence,t+POLICY['lease_seconds'],t,now(),run_id))
            pid=db.execute('SELECT project_id FROM search_runs WHERE id=?',(run_id,)).fetchone()[0]
        self.worker_claim=(run_id,owner,fence)
        return pid

    def heartbeat(self):
        if not self.worker_claim:return False
        rid,owner,fence=self.worker_claim;t=time.time()
        with self.connect() as db:
            return db.execute("UPDATE search_jobs SET lease_until=?,heartbeat=?,updated_at=? WHERE run_id=? AND owner=? AND fence=? AND desired='RUN' AND lease_until>?",(t+POLICY['lease_seconds'],t,now(),rid,owner,fence,t)).rowcount==1

    def worker_progress(self):
        rid,owner,fence=self.worker_claim
        with self.connect() as db:db.execute('UPDATE search_jobs SET failures=0 WHERE run_id=? AND owner=? AND fence=?',(rid,owner,fence))

    def worker_stop(self,reason,terminal=False):
        if not self.worker_claim:return
        rid,owner,fence=self.worker_claim
        with self.connect() as db:
            db.execute("UPDATE search_jobs SET desired=?,owner=NULL,lease_until=0,reason=?,revision=revision+1,updated_at=? WHERE run_id=? AND owner=? AND fence=?",('DONE' if terminal else 'PAUSE',reason,now(),rid,owner,fence))

    def resource_reason(self,run_id):
        if shutil.disk_usage(self.path.parent).free<POLICY['min_disk_free_bytes']:return 'DISK_FREE_LIMIT'
        if self.path.stat().st_size>=POLICY['max_database_bytes']:return 'DATABASE_SIZE_LIMIT'
        with self.connect() as db:size=db.execute('SELECT COALESCE(SUM(length(CAST(body AS BLOB))),0) FROM search_checkpoints WHERE run_id=?',(run_id,)).fetchone()[0]
        if size>=POLICY['max_run_checkpoint_bytes']:return 'CHECKPOINT_STORAGE_LIMIT'
        return None

    def runnable_jobs(self):
        with self.connect() as db:
            return [r[0] for r in db.execute("SELECT run_id FROM search_jobs WHERE desired='RUN' AND lease_until<=? ORDER BY updated_at",(time.time(),))]

    def candidate_detail(self,project_id,run_id,key):
        result=self.search_candidate(project_id,run_id,key)
        if result['recorded_evaluation_sha256']!=result['reproduced_evaluation_sha256']:
            raise GeometryError('CANDIDATE_REPRODUCTION','후보 재검사 결과가 달라 선택할 수 없습니다.',409)
        result['scene']=scene(result['evaluation'],self.template_versions(project_id))
        return result

    def select_candidate(self,project_id,run_id,key,data):
        p=self.get(project_id)
        if p['revision']!=data.expected_revision:raise ConflictError()
        run=self._read_search(project_id,run_id);detail=self.candidate_detail(project_id,run_id,key);ev=detail['evaluation']
        if ev['status']=='FAIL':raise GeometryError('FAILED_SELECTION','실패 후보는 선택할 수 없습니다.',409)
        if ev['status']=='UNKNOWN' and not data.acknowledge_conditional:raise GeometryError('CONDITIONAL_ACK','미정 항목이 있는 조건부 선택임을 확인하세요.',409)
        templates=[v for v in self.template_versions(project_id) if v['id'] in {r['id'] for r in ev['template_versions']}]
        snapshot={'id':str(uuid4()),'project_id':project_id,'name':data.name,'created_at':now(),'data_class':p['data_class'],
                  'run_id':run_id,'source_checkpoint_id':detail['source_checkpoint_id'],'source_run_revision':detail['source_run_revision'],'candidate_key':key,
                  'selection_policy':'selected-layout-1','worker_policy':copy.deepcopy(POLICY),'evaluation':ev,
                  'evaluation_sha256':detail['reproduced_evaluation_sha256'],'scene':detail['scene'],'template_packets':templates,
                  'dependencies':dependencies(p),'dependencies_sha256':canonical_hash(dependencies(p)),
                  'site_reference':{'boundary_version_id':p['site']['boundary_version_id'],'coordinate_system':ev['coordinate_system'],
                                    'unit':'m','axis_order':'xy','origin':[0,0],'rotation_deg':0,
                                    'elevation_reference':'동별 base_elevation_m 및 템플릿 elevation_datum에 고정',
                                    'selected_parcel_ids':copy.deepcopy(p['site']['selected_parcel_ids'])},
                  'conditional_acknowledged':data.acknowledge_conditional,'actual_site_verified':False,
                  'underground':{'status':'NEEDS_INPUT','core_connection_levels':None,'core_connection_reason':'지하 연결 레벨·출입점 미검수',
                      'structural_reservations':None,'structural_reason':'기초·구조 예약 미제공',
                      'allowed_geometry':None,'entrance_points':None,'depth_range_m':None,
                      'reason':'P08에서 유한 지하 범위·진입·깊이를 별도 설정. 지상 선택을 수정하지 않음'}}
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            current=self.upgrade(json.loads(db.execute('SELECT body FROM projects WHERE id=?',(project_id,)).fetchone()[0]))
            if current['revision']!=data.expected_revision or canonical_hash(dependencies(current))!=snapshot['dependencies_sha256']:raise ConflictError()
            snapshot['version']=db.execute('SELECT COALESCE(MAX(version),0)+1 FROM selected_layout_versions WHERE project_id=?',(project_id,)).fetchone()[0]
            snapshot['sha256']=canonical_hash(snapshot)
            db.execute('INSERT INTO selected_layout_versions VALUES (?,?,?,?)',(snapshot['id'],project_id,snapshot['version'],json.dumps(snapshot,ensure_ascii=False,allow_nan=False)))
            current.update(revision=current['revision']+1,stage='P07',updated_at=now(),selected_layout={'id':snapshot['id'],'version':snapshot['version'],'sha256':snapshot['sha256']})
            db.execute('UPDATE projects SET revision=?,body=? WHERE id=?',(current['revision'],json.dumps(current,ensure_ascii=False),project_id))
        return {'project':current,'selection':self.get_selection(project_id,snapshot['id'])}

    def get_selection(self,project_id,selection_id):
        with self.connect() as db:row=db.execute('SELECT body FROM selected_layout_versions WHERE id=? AND project_id=?',(selection_id,project_id)).fetchone()
        if not row:raise KeyError(selection_id)
        s=json.loads(row[0])
        if canonical_hash({k:v for k,v in s.items() if k!='sha256'})!=s['sha256']:raise GeometryError('SELECTION_CORRUPT','선택 버전 무결성을 확인할 수 없습니다.',503)
        return {'snapshot':s,'is_current':s['dependencies_sha256']==canonical_hash(dependencies(self.get(project_id)))}

    def selections(self,project_id):
        self.get(project_id)
        with self.connect() as db:ids=[r[0] for r in db.execute('SELECT id FROM selected_layout_versions WHERE project_id=? ORDER BY version DESC',(project_id,))]
        return [self.get_selection(project_id,i) for i in ids]


def scene(evaluation,versions):
    """Rigid display projection of the exact pinned packet; never a second area/count engine."""
    from .floor_profiles import scene_versions
    versions=scene_versions(versions,evaluation['input'].get('floor_profiles',[]))
    bank={v['id']:v['input'] for v in versions};floors=[]
    for placement in evaluation['input']['placements']:
        t=bank[placement['template_version_id']];ref=t['reference_point'];plans={p['id']:p for p in t['plans']}
        def move(g):return mapping(affinity.translate(affinity.rotate(shape(g),placement['rotation_deg'],origin=tuple(ref)),placement['x_m']-ref[0],placement['y_m']-ref[1]))
        for f in t['floors']:
            plan=plans[f['plan_id']]
            floors.append({'building_id':placement['id'],'floor_no':f['floor_no'],'kind':f['kind'],
                           'z_bottom_m':placement['base_elevation_m']+f['elevation_m'],
                           'z_top_m':placement['base_elevation_m']+f['elevation_m']+f['height_m'],
                           'geometry':move(plan['outline']),'cores':[{'id':c['id'],'geometry':move(c['geometry']),
                           'stairs':move(c['stairs']) if c.get('stairs') else None,
                           'elevators':[move(g) for g in c['elevators']],
                           'entrance':move(mapping(Point(c['entrance'])))['coordinates'] if c.get('entrance') else None,
                           'basement_anchor':move(mapping(Point(c['basement_anchor'])))['coordinates'] if c.get('basement_anchor') else None,
                           'basement_level_m':placement['base_elevation_m']+c['basement_level_m'] if c.get('basement_level_m') is not None else None,
                           'unknown_reason':c.get('unknown_reason')} for c in plan['cores']]})
    return json.loads(json.dumps({'unit':'m','axis_order':'xy','coordinate_system':evaluation['coordinate_system'],'site':evaluation['display']['site'],'floors':floors}))
