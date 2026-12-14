"""P06 atomic, optimistic search steps and immutable checkpoints. P07 worker is separate."""
import copy
import json
from datetime import datetime, timezone
from uuid import uuid4

from .store import ProjectStore, ConflictError
from .geometry import canonical_hash, GeometryError
from .evaluation import dependencies, evaluate, POLICY as EVALUATION_POLICY
from .layout_search import SearchInput, prepare, initial_state, advance, public_run, evaluation_input, POLICY


def validate_domain_receipt(receipt,raw,deps):
    if (not isinstance(receipt,dict) or receipt.get('object_type')!='AutomaticSearchDomainReceipt'
            or receipt.get('status')!='READY_CONDITIONAL_GEOMETRY'
            or receipt.get('sha256')!=canonical_hash({k:v for k,v in receipt.items() if k!='sha256'})
            or receipt.get('search_input_sha256')!=canonical_hash(raw)
            or not isinstance(receipt.get('inputs'),dict)
            or receipt['inputs'].get('dependencies')!=deps):
        raise GeometryError('AUTO_DOMAIN_RECEIPT','자동 탐색 범위와 생성 근거의 버전이 다릅니다.',409)


class SearchStore(ProjectStore):
    def __init__(self,path):
        super().__init__(path)
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS search_runs (id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id), revision INTEGER NOT NULL, body TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS search_checkpoints (id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES search_runs(id), sequence INTEGER NOT NULL, body TEXT NOT NULL, UNIQUE(run_id,sequence))')
            for action in ['UPDATE','DELETE']:
                db.execute(f"CREATE TRIGGER IF NOT EXISTS search_checkpoints_immutable_{action.lower()} BEFORE {action} ON search_checkpoints BEGIN SELECT RAISE(ABORT,'Immutable search checkpoint'); END")

    def _read_search(self,project_id,run_id):
        with self.connect() as db:
            row=db.execute('SELECT body,revision FROM search_runs WHERE id=? AND project_id=?',(run_id,project_id)).fetchone()
        if row is None:raise KeyError(run_id)
        try:
            run=json.loads(row[0]);valid=canonical_hash({k:v for k,v in run.items() if k!='sha256'})==run['sha256']
            with self.connect() as db:
                checkpoint=db.execute('SELECT body FROM search_checkpoints WHERE id=? AND run_id=? AND sequence=?',(run['checkpoint_id'],run_id,run['revision'])).fetchone()
            valid=valid and run['revision']==row[1] and checkpoint is not None and checkpoint[0]==row[0]
        except (ValueError,KeyError,TypeError):valid=False
        if not valid:
            raise GeometryError('SEARCH_CHECKPOINT_CORRUPT','탐색 저장점 무결성을 확인할 수 없습니다. 복구 검토가 필요합니다.',503)
        return run

    def _resources(self,project_id):
        p=self.get(project_id)
        return p,self.template_versions(project_id),self.get_version(project_id,p['site']['boundary_version_id']) if p['site']['boundary_version_id'] else None

    def _seal(self,run):
        run.pop('sha256',None);run['checkpoint_id']=str(uuid4());run['sha256']=canonical_hash(run)
        return json.dumps(run,ensure_ascii=False,allow_nan=False)

    def create_search(self,project_id,data,*,domain_generation=None):
        p,versions,boundary=self._resources(project_id)
        if p['revision']!=data.expected_revision:raise ConflictError()
        prepared=prepare(data,p,versions,boundary);now=datetime.now(timezone.utc).isoformat()
        deps=dependencies(p)
        if domain_generation is not None:
            validate_domain_receipt(domain_generation,data.model_dump(mode='json',exclude={'expected_revision'}),deps)
        run={'id':str(uuid4()),'project_id':project_id,'revision':1,'name':data.name,'data_class':data.data_class,
             'created_at':now,'updated_at':now,'input':data.model_dump(mode='json',exclude={'expected_revision'}),
             'policy':copy.deepcopy(POLICY),'evaluation_policy':copy.deepcopy(EVALUATION_POLICY),
             'dependencies':deps,'dependencies_sha256':canonical_hash(deps),
             'template_versions':[{'id':v,'sha256':b['source_sha256']} for v,b in prepared['bank'].items()],
             'state':initial_state(data,prepared)}
        if domain_generation is not None:run['domain_generation']=copy.deepcopy(domain_generation)
        body=self._seal(run)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            raw=db.execute('SELECT body FROM projects WHERE id=?',(project_id,)).fetchone()
            if raw is None:raise KeyError(project_id)
            current=self.upgrade(json.loads(raw[0]))
            if current['revision']!=data.expected_revision or canonical_hash(dependencies(current))!=run['dependencies_sha256']:raise ConflictError()
            db.execute('INSERT INTO search_runs VALUES (?,?,?,?)',(run['id'],project_id,1,body))
            db.execute('INSERT INTO search_checkpoints VALUES (?,?,?,?)',(run['checkpoint_id'],run['id'],1,body))
            current.update(revision=current['revision']+1,stage='P06',updated_at=now)
            db.execute('UPDATE projects SET revision=?,body=? WHERE id=?',(current['revision'],json.dumps(current,ensure_ascii=False),project_id))
        return {'project':current,'run':public_run(run,current)}

    def search_runs(self,project_id):
        p=self.get(project_id)
        with self.connect() as db:ids=[r[0] for r in db.execute('SELECT id FROM search_runs WHERE project_id=? ORDER BY rowid DESC',(project_id,))]
        return [public_run(self._read_search(project_id,rid),p) for rid in ids]

    def get_search(self,project_id,run_id):return public_run(self._read_search(project_id,run_id),self.get(project_id))

    def _commit_search(self,project_id,run,expected_revision):
        run['revision']=expected_revision+1;run['updated_at']=datetime.now(timezone.utc).isoformat();body=self._seal(run)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            self._assert_search_writer(db,run['id'])
            raw=db.execute('SELECT body FROM projects WHERE id=?',(project_id,)).fetchone()
            if raw is None:raise KeyError(project_id)
            p=self.upgrade(json.loads(raw[0]))
            if not public_run(run,p)['is_current']:raise GeometryError('STALE_SEARCH_INPUT','경계·규칙·주동·정책이 바뀌었습니다. 새 탐색을 생성하세요.',409)
            changed=db.execute('UPDATE search_runs SET revision=?,body=? WHERE id=? AND project_id=? AND revision=?',
                (run['revision'],body,run['id'],project_id,expected_revision))
            if changed.rowcount!=1:raise ConflictError()
            db.execute('INSERT INTO search_checkpoints VALUES (?,?,?,?)',(run['checkpoint_id'],run['id'],run['revision'],body))
        return public_run(run,p)

    def _assert_search_writer(self,db,run_id):
        """P07 overrides this inside the same checkpoint transaction for fencing."""
        pass

    def step_search(self,project_id,run_id,data):
        run=self._read_search(project_id,run_id);p,versions,boundary=self._resources(project_id)
        if run['revision']!=data.expected_run_revision:raise ConflictError()
        if not public_run(run,p)['is_current']:raise GeometryError('STALE_SEARCH_INPUT','입력 버전이 변경됐습니다. 이전 기록은 보존하고 새 탐색을 생성하세요.',409)
        raw=SearchInput(expected_revision=p['revision'],**run['input']);prepared=prepare(raw,p,versions,boundary)
        run['state']=advance(raw,run['state'],prepared,p,versions,boundary,data.attempts)
        return self._commit_search(project_id,run,data.expected_run_revision)

    def control_search(self,project_id,run_id,data):
        run=self._read_search(project_id,run_id);p=self.get(project_id)
        if run['revision']!=data.expected_run_revision:raise ConflictError()
        state=run['state'];terminal=state['status'] in ['CANCELLED','OPTIMUM_PROVEN_DISCRETE','INFEASIBLE_PROVEN_DISCRETE','EXHAUSTED_CONDITIONAL']
        if terminal:raise GeometryError('SEARCH_STATE','종료한 실행 기록은 유지하고 새 실행을 생성하세요.',409)
        if data.action=='PAUSE':state['status']='PAUSED_BY_USER'
        elif data.action=='CANCEL':state['status']='CANCELLED'
        elif state['status']=='PAUSED_BY_USER':state['status']='PAUSED_RESOURCE'
        else:raise GeometryError('SEARCH_STATE','사용자 일시정지 상태에서만 재개하세요.',409)
        return self._commit_search(project_id,run,data.expected_run_revision)

    def search_candidate(self,project_id,run_id,key):
        run=self._read_search(project_id,run_id);p,versions,boundary=self._resources(project_id)
        if not public_run(run,p)['is_current']:raise GeometryError('STALE_SEARCH_INPUT','이전 입력의 후보입니다. 새 입력으로 재평가해야 합니다.',409)
        row=next((r for bucket in run['state']['archives'].values() for r in bucket if r['key']==key),None)
        if row is None:
            row=next((r for bucket in run['state'].get('count_leaders',{}).values()
                      for r in bucket.values() if r['key']==key),None)
        if row is None:raise KeyError(key)
        raw=SearchInput(expected_revision=p['revision'],**run['input'])
        result=evaluate(evaluation_input(raw,p,row['placements']),p,versions,boundary)
        return {'run_id':run_id,'source_checkpoint_id':run['checkpoint_id'],'source_run_revision':run['revision'],'candidate_key':key,'recorded_evaluation_sha256':row['evaluation_sha256'],
                'reproduced_evaluation_sha256':canonical_hash(result),'evaluation':result}
