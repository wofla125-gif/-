"""Immutable P08 input/structure/plan versions pinned to an immutable ground selection."""
import json
from uuid import uuid4
from .worker_store import WorkerStore,now
from .store import ConflictError
from .geometry import canonical_hash,GeometryError
from .parking import context_result,evaluate_parking,POLICY
from .parking_generate import generate

class ParkingStore(WorkerStore):
    def __init__(self,path):
        super().__init__(path)
        from .parking_exploration import initialize
        initialize(self)
        with self.connect() as db:
            for table in ['parking_context_versions','structure_planning_versions','parking_plan_versions']:
                db.execute(f'CREATE TABLE IF NOT EXISTS {table} (id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id),version INTEGER NOT NULL,body TEXT NOT NULL,UNIQUE(project_id,version))')
                for action in ['UPDATE','DELETE']:
                    db.execute(f"CREATE TRIGGER IF NOT EXISTS {table}_immutable_{action.lower()} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'Immutable P08 version'); END")

    def _selection(self,pid,sid,require_current=True):
        p=self.get(pid);result=self.get_selection(pid,sid)
        if require_current and (not result['is_current'] or p.get('selected_layout',{}).get('id')!=sid):raise GeometryError('STALE_GROUND_SELECTION','현재 조건의 명시 선택 지상 버전으로 새 입력을 만드세요.',409)
        return p,result['snapshot']

    def _read_parking(self,table,pid,vid):
        with self.connect() as db:r=db.execute(f'SELECT body FROM {table} WHERE project_id=? AND id=?',(pid,vid)).fetchone()
        if not r:raise KeyError(vid)
        try:
            record=json.loads(r[0]);valid=canonical_hash({k:v for k,v in record.items() if k!='sha256'})==record['sha256']
        except (ValueError,KeyError,TypeError,AttributeError):valid=False
        if not valid:raise GeometryError('PARKING_HASH','지하 버전의 무결성을 확인할 수 없습니다.',503)
        return record

    def parking_context(self,pid,vid):
        c=self._read_parking('parking_context_versions',pid,vid)
        p=self.get(pid);s=self.get_selection(pid,c['selected_layout']['id'])
        return {'context':c,'is_current':s['is_current'] and p.get('selected_layout',{}).get('id')==c['selected_layout']['id'] and c['policy']==POLICY}

    def parking_contexts(self,pid):
        self.get(pid)
        with self.connect() as db:ids=[r[0] for r in db.execute('SELECT id FROM parking_context_versions WHERE project_id=? ORDER BY version DESC',(pid,))]
        return [self.parking_context(pid,i) for i in ids]

    def save_parking_context(self,pid,data):
        p,s=self._selection(pid,data.selected_layout_id)
        if p['revision']!=data.expected_revision:raise ConflictError()
        ctx=context_result(data,s)
        context={'id':str(uuid4()),'project_id':pid,'created_at':now(),'name':data.name,'data_class':data.data_class,
                 'selected_layout':{'id':s['id'],'version':s['version'],'sha256':s['sha256']},**ctx}
        structure={'id':str(uuid4()),'project_id':pid,'created_at':now(),'selected_layout':context['selected_layout'],
                   'context_id':context['id'],'context_input_sha256':canonical_hash(context['input']),
                   'geometry_policy_version':POLICY['version'],'basement_envelope_reference':{'context_id':context['id'],'geometry_sha256':canonical_hash(context['input']['envelope'])},
                   'policy':POLICY,'result':ctx['structure']}
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE');current=self.upgrade(json.loads(db.execute('SELECT body FROM projects WHERE id=?',(pid,)).fetchone()[0]))
            if current['revision']!=data.expected_revision:raise ConflictError()
            for table,obj in [('structure_planning_versions',structure),('parking_context_versions',context)]:
                obj['version']=db.execute(f'SELECT COALESCE(MAX(version),0)+1 FROM {table} WHERE project_id=?',(pid,)).fetchone()[0]
                if obj is context:obj['structure_planning']={k:structure[k] for k in ['id','version','sha256']}
                obj['sha256']=canonical_hash(obj)
                db.execute(f'INSERT INTO {table} VALUES (?,?,?,?)',(obj['id'],pid,obj['version'],json.dumps(obj,ensure_ascii=False,allow_nan=False)))
            current.update(revision=current['revision']+1,stage='P08',updated_at=now())
            db.execute('UPDATE projects SET revision=?,body=? WHERE id=?',(current['revision'],json.dumps(current,ensure_ascii=False),pid))
        return {'project':current,**self.parking_context(pid,context['id'])}

    def _context(self,pid,cid,sha):
        result=self.parking_context(pid,cid);c=result['context']
        if c['sha256']!=sha:raise GeometryError('PARKING_CONTEXT_HASH','지하 입력 해시가 다릅니다.',409)
        if not result['is_current']:raise GeometryError('STALE_PARKING_CONTEXT','지상 선택·규칙·주동·정책이 바뀌었습니다. 새 지하 입력으로 재검사하세요.',409)
        _,s=self._selection(pid,c['selected_layout']['id'])
        structure=self._read_parking('structure_planning_versions',pid,c['structure_planning']['id'])
        if structure['sha256']!=c['structure_planning']['sha256']:raise GeometryError('STRUCTURE_HASH','구조 기획 버전을 확인하세요.',503)
        return c,s

    def generate_parking(self,pid,data):
        c,s=self._context(pid,data.context_id,data.context_sha256);candidate=generate(c,data)
        return {'candidate':candidate.model_dump(mode='json'),'evaluation':evaluate_parking(c,candidate,s)}

    def preview_parking(self,pid,data):
        c,s=self._context(pid,data.context_id,data.context_sha256)
        return evaluate_parking(c,data.candidate,s)

    def save_parking_plan(self,pid,data):
        p=self.get(pid)
        if p['revision']!=data.expected_revision:raise ConflictError()
        c,s=self._context(pid,data.context_id,data.context_sha256);evaluation=evaluate_parking(c,data.candidate,s)
        plan={'id':str(uuid4()),'project_id':pid,'created_at':now(),'data_class':s['data_class'],'policy':POLICY,
              'context':{k:c[k] for k in ['id','version','sha256']},'structure_planning':c['structure_planning'],
              'selected_layout':c['selected_layout'],'evaluation':evaluation,'evaluation_sha256':canonical_hash(evaluation)}
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE');current=self.upgrade(json.loads(db.execute('SELECT body FROM projects WHERE id=?',(pid,)).fetchone()[0]))
            if current['revision']!=data.expected_revision:raise ConflictError()
            plan['version']=db.execute('SELECT COALESCE(MAX(version),0)+1 FROM parking_plan_versions WHERE project_id=?',(pid,)).fetchone()[0]
            plan['sha256']=canonical_hash(plan)
            db.execute('INSERT INTO parking_plan_versions VALUES (?,?,?,?)',(plan['id'],pid,plan['version'],json.dumps(plan,ensure_ascii=False,allow_nan=False)))
            current.update(revision=current['revision']+1,stage='P08',updated_at=now())
            db.execute('UPDATE projects SET revision=?,body=? WHERE id=?',(current['revision'],json.dumps(current,ensure_ascii=False),pid))
        return {'project':current,'plan':plan,'is_current':True}

    def parking_plan(self,pid,vid):
        plan=self._read_parking('parking_plan_versions',pid,vid)
        context=self.parking_context(pid,plan['context']['id'])
        return {'plan':plan,'is_current':context['is_current'] and plan['policy']==POLICY}

    def parking_plans(self,pid):
        self.get(pid)
        with self.connect() as db:ids=[r[0] for r in db.execute('SELECT id FROM parking_plan_versions WHERE project_id=? ORDER BY version DESC',(pid,))]
        return [self.parking_plan(pid,i) for i in ids]
