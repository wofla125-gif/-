"""Immutable integration versions and dependency invalidation; the ground pointer is never written."""
import json
from uuid import uuid4
from .parking_store import ParkingStore
from .worker_store import now
from .store import ConflictError
from .geometry import canonical_hash,GeometryError
from .multilevel import POLICY,evaluate_integration
from .multilevel_models import IntegrationInput

class IntegrationStore(ParkingStore):
    def __init__(self,path):
        super().__init__(path)
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS parking_integration_versions (id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id),version INTEGER NOT NULL,body TEXT NOT NULL,UNIQUE(project_id,version))')
            for action in ['UPDATE','DELETE']:
                db.execute(f"CREATE TRIGGER IF NOT EXISTS parking_integration_immutable_{action.lower()} BEFORE {action} ON parking_integration_versions BEGIN SELECT RAISE(ABORT,'Immutable P09 version'); END")

    def preview_integration(self,pid,data):
        c,s=self._context(pid,data.base_context_id,data.base_context_sha256)
        return evaluate_integration(data,c,s)

    def save_integration(self,pid,data):
        p=self.get(pid)
        if p['revision']!=data.expected_revision:raise ConflictError()
        c,s=self._context(pid,data.base_context_id,data.base_context_sha256)
        evaluation=evaluate_integration(data,c,s)
        # Persist the actual generated raw candidates too; future replay never trusts an old total.
        for level,result in zip(evaluation['input']['levels'],evaluation['levels']):
            if level['id']!=result['id']:raise RuntimeError('floor order mismatch')
            level['candidate']=result['evaluation']['candidate']
        record={'id':str(uuid4()),'project_id':pid,'created_at':now(),'data_class':data.data_class,'policy':POLICY,
          'base_context':{k:c[k] for k in ['id','version','sha256']},'selected_layout':c['selected_layout'],
          'structure_planning':c['structure_planning'],'evaluation':evaluation,'evaluation_sha256':canonical_hash(evaluation)}
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            current=self.upgrade(json.loads(db.execute('SELECT body FROM projects WHERE id=?',(pid,)).fetchone()[0]))
            if current['revision']!=data.expected_revision:raise ConflictError()
            record['version']=db.execute('SELECT COALESCE(MAX(version),0)+1 FROM parking_integration_versions WHERE project_id=?',(pid,)).fetchone()[0]
            record['sha256']=canonical_hash(record)
            db.execute('INSERT INTO parking_integration_versions VALUES (?,?,?,?)',(record['id'],pid,record['version'],json.dumps(record,ensure_ascii=False,allow_nan=False)))
            current.update(revision=current['revision']+1,stage='P09',updated_at=now())
            db.execute('UPDATE projects SET revision=?,body=? WHERE id=?',(current['revision'],json.dumps(current,ensure_ascii=False),pid))
        return {'project':current,'integration':record,'is_current':True}

    def integration(self,pid,vid):
        r=self._read_parking('parking_integration_versions',pid,vid)
        c=self.parking_context(pid,r['base_context']['id'])
        return {'integration':r,'is_current':c['is_current'] and c['context']['sha256']==r['base_context']['sha256'] and r['policy']==POLICY}

    def integrations(self,pid):
        self.get(pid)
        with self.connect() as db:ids=[r[0] for r in db.execute('SELECT id FROM parking_integration_versions WHERE project_id=? ORDER BY version DESC',(pid,))]
        return [self.integration(pid,i) for i in ids]

    def reinspect_integration(self,pid,vid):
        r=self.integration(pid,vid)
        if not r['is_current']:raise GeometryError('STALE_INTEGRATION','지상 선택 또는 종속 입력이 바뀌었습니다. 현재 입력으로 새 통합 버전을 만드세요.',409)
        raw=dict(r['integration']['evaluation']['input'],expected_revision=self.get(pid)['revision'])
        return self.preview_integration(pid,IntegrationInput(**raw))
