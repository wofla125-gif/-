"""One server projection of rechecked frozen ledgers for all output formats."""
import copy,json,hashlib
from uuid import uuid4
from typing import Literal
from pydantic import Field
from .models import StrictInput
from .multilevel_store import IntegrationStore
from .geometry import GeometryError,canonical_hash
from .store import ConflictError
from .evaluation import evaluate,EvaluationInput
from .worker_store import scene,now
from .project_archive import archive,restore,privacy

EXPORT_POLICY='integrated-export-2'

class ExportInput(StrictInput):
    expected_revision:int=Field(ge=1)
    integration_id:str|None=None
    integration_sha256:str|None=Field(default=None,pattern=r'^[a-f0-9]{64}$')
    scope:Literal['CURRENT','HISTORICAL_READ_ONLY']='CURRENT'

class ResumeInput(StrictInput):
    archive:dict
    expected_data_class:Literal['REAL','SYNTHETIC_TEST']

class ExportStore(IntegrationStore):
    def __init__(self,path):
        super().__init__(path)
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS resume_imports (project_id TEXT PRIMARY KEY REFERENCES projects(id),archive_sha256 TEXT NOT NULL,body TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS export_versions (id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id),version INTEGER NOT NULL,body TEXT NOT NULL,package BLOB NOT NULL,UNIQUE(project_id,version))')
            for action in ['UPDATE','DELETE']:db.execute(f"CREATE TRIGGER IF NOT EXISTS export_versions_immutable_{action.lower()} BEFORE {action} ON export_versions BEGIN SELECT RAISE(ABORT,'Immutable export'); END")

    def imported(self,pid,table,vid):
        with self.connect() as db:r=db.execute('SELECT body FROM resume_imports WHERE project_id=?',(pid,)).fetchone()
        return bool(r and vid in json.loads(r[0]).get(table,[]))

    def get(self,pid):
        project=super().get(pid)
        rules=project.get('regulations',{})
        if rules.get('draft_id') and self.imported(pid,'rule_drafts',rules['draft_id']):
            rules.update(is_current=False,status='STALE',import_status='HISTORICAL_REINSPECTION_REQUIRED',
                         stale_reason='복원된 법규 근거 이력입니다. 현재 갑지·공식자료를 다시 조회해 새 초안을 만드세요.')
            project['regulatory_status']='UNKNOWN'
        from .real_rules import attach
        attach(self,project)
        from .planning import current_view
        current_view(project)  # Compare new plans against the projected, quarantined rule state.
        brief=project.get('planning_brief')
        if brief and self.imported(pid,'planning_versions',brief['id']):
            brief.update(is_current=False,import_status='HISTORICAL_REINSPECTION_REQUIRED',
                         stale_reason='복원된 계획 이력입니다. 원자료로 새 계획 조건을 생성하세요.')
        return project

    def list(self):
        return [self.get(p['id']) for p in super().list()]

    def get_selection(self,pid,sid):
        r=super().get_selection(pid,sid)
        if self.imported(pid,'selected_layout_versions',sid):r.update(is_current=False,import_status='HISTORICAL_REINSPECTION_REQUIRED')
        return r

    def get_search(self,pid,rid):
        r=super().get_search(pid,rid)
        if self.imported(pid,'search_runs',rid):
            r=copy.deepcopy(r);r.update(is_current=False,import_status='HISTORICAL_REINSPECTION_REQUIRED');r['state']['proof']=None
        return r

    def evaluations(self,pid):
        rows=super().evaluations(pid)
        for r in rows:
            if self.imported(pid,'evaluation_versions',r['id']):r.update(is_current=False,import_status='HISTORICAL_REINSPECTION_REQUIRED')
        return rows

    def command_job(self,pid,rid,data):
        if self.imported(pid,'search_runs',rid) and data.action=='START':raise GeometryError('RESTORED_HISTORY','복원한 탐색은 이력입니다. 원입력으로 새 탐색을 만들고 후보를 재검사하세요.',409)
        return super().command_job(pid,rid,data)

    def step_search(self,pid,rid,data):
        if self.imported(pid,'search_runs',rid):raise GeometryError('RESTORED_HISTORY','복원한 탐색은 이력입니다. 원입력으로 새 탐색을 만드세요.',409)
        return super().step_search(pid,rid,data)

    def control_search(self,pid,rid,data):
        if self.imported(pid,'search_runs',rid):raise GeometryError('RESTORED_HISTORY','복원한 탐색은 이력입니다. 원입력으로 새 탐색을 만드세요.',409)
        return super().control_search(pid,rid,data)

    def resume_archive(self,pid):return archive(self,pid)
    def restore_archive(self,data):return restore(self,data.archive,data.expected_data_class)

    def create_export(self,pid,data):
        from .export_formats import package
        summary,a=self.export_summary(pid,data);body,manifest=package(summary,a)
        record={'id':str(uuid4()),'project_id':pid,'created_at':now(),'policy_version':EXPORT_POLICY,'source_revision':data.expected_revision,
          'summary':summary,'manifest':manifest,'package_sha256':hashlib.sha256(body).hexdigest()}
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT revision FROM projects WHERE id=?',(pid,)).fetchone()[0]!=data.expected_revision:raise ConflictError()
            record['version']=db.execute('SELECT COALESCE(MAX(version),0)+1 FROM export_versions WHERE project_id=?',(pid,)).fetchone()[0]
            record['sha256']=canonical_hash(record)
            db.execute('INSERT INTO export_versions VALUES (?,?,?,?,?)',(record['id'],pid,record['version'],json.dumps(record,ensure_ascii=False),body))
        return self.export_record(pid,record['id'])

    def export_record(self,pid,vid):
        with self.connect() as db:row=db.execute('SELECT body FROM export_versions WHERE project_id=? AND id=?',(pid,vid)).fetchone()
        if not row:raise KeyError(vid)
        record=json.loads(row[0])
        if canonical_hash({k:v for k,v in record.items() if k!='sha256'})!=record['sha256']:raise GeometryError('EXPORT_CORRUPT','출력 버전 무결성을 확인할 수 없습니다.',503)
        current=record['source_revision']==self.get(pid)['revision'] and record['summary']['scope']=='CURRENT' and record.get('policy_version')==EXPORT_POLICY
        if record['summary']['selection']:current=current and self.get_selection(pid,record['summary']['selection']['id'])['is_current']
        if record['summary']['integration']:current=current and self.integration(pid,record['summary']['integration']['id'])['is_current']
        return {'export':record,'is_current':bool(current),'reinspection_reason':'OUTPUT_FORMAT_POLICY_CHANGED' if record.get('policy_version')!=EXPORT_POLICY else None}

    def export_versions(self,pid):
        self.get(pid)
        with self.connect() as db:ids=[r[0] for r in db.execute('SELECT id FROM export_versions WHERE project_id=? ORDER BY version DESC',(pid,))]
        return [self.export_record(pid,vid) for vid in ids]

    def export_bytes(self,pid,vid):
        r=self.export_record(pid,vid);record=r['export']
        if record.get('policy_version')!=EXPORT_POLICY:raise GeometryError('EXPORT_FORMAT_CHANGED','출력 형식 규칙이 바뀌었습니다. 원래 버전은 보존하고 현재 형식으로 새 패키지를 준비하세요.',409)
        if record['summary']['scope']=='CURRENT' and not r['is_current']:raise GeometryError('STALE_EXPORT','입력 또는 출력 형식 규칙이 바뀐 기록입니다. 현재 규칙으로 새 패키지를 준비하세요.',409)
        with self.connect() as db:body=db.execute('SELECT package FROM export_versions WHERE id=? AND project_id=?',(vid,pid)).fetchone()[0]
        if hashlib.sha256(body).hexdigest()!=record['package_sha256']:raise GeometryError('EXPORT_CORRUPT','출력 파일 해시가 다릅니다.',503)
        return body,record

    def export_summary(self,pid,data):
        p=self.get(pid)
        if p['revision']!=data.expected_revision:raise ConflictError()
        a=archive(self,pid);historical=data.scope=='HISTORICAL_READ_ONLY';integration=None;selection=None;ground=None
        if bool(data.integration_id)!=bool(data.integration_sha256):raise GeometryError('EXPORT_REFERENCE','통합 버전 ID와 해시를 함께 지정하세요.')
        if data.integration_id:
            stored=self.integration(pid,data.integration_id);integration=stored['integration']
            if integration['sha256']!=data.integration_sha256:raise GeometryError('EXPORT_HASH','통합 버전 해시가 다릅니다.',409)
            if not historical and not stored['is_current']:raise GeometryError('STALE_EXPORT','이전 입력입니다. 현재 입력으로 재검사하거나 과거 기록으로 명시해 출력하세요.',409)
            selection=self.get_selection(pid,integration['selected_layout']['id'])['snapshot']
        elif p.get('selected_layout'):
            selected=self.get_selection(pid,p['selected_layout']['id']);selection=selected['snapshot']
            if not historical and not selected['is_current']:raise GeometryError('STALE_EXPORT','선택 지상을 현재 입력으로 다시 검토하세요.',409)
        if selection:
            ground=selection['evaluation']
            if not historical:
                boundary=self.get_version(pid,p['site']['boundary_version_id']) if p['site']['boundary_version_id'] else None
                fresh=evaluate(EvaluationInput(expected_revision=p['revision'],**ground['input']),p,self.template_versions(pid),boundary)
                if canonical_hash(fresh)!=selection['evaluation_sha256'] or scene(fresh,self.template_versions(pid))!=selection['scene']:
                    raise GeometryError('EXPORT_REPRODUCTION','고정 지상 형상·원장을 독립 재현하지 못했습니다.',409)
                if integration:
                    fresh_i=self.reinspect_integration(pid,integration['id'])
                    if canonical_hash(fresh_i)!=integration['evaluation_sha256']:raise GeometryError('EXPORT_REPRODUCTION','고정 지하 통합 형상·원장을 독립 재현하지 못했습니다.',409)
        by_table={t:{r['id']:json.loads(r['body']) for r in rows} for t,rows in a['tables'].items()}
        draft_id=ground['dependencies']['rule_draft_id'] if ground else p.get('regulations',{}).get('draft_id')
        draft=by_table['rule_drafts'].get(draft_id)
        rows=[]
        def polygon(oid,kind,g,z=0.,level=None,status=None):
            if g:rows.append({'id':oid,'kind':kind,'level_id':level,'geometry':g,'z_m':z,'status':status})
        fixed_scene=selection['scene'] if selection else {'site':None,'floors':[]}
        polygon('site','SITE',fixed_scene['site'])
        for floor in fixed_scene['floors']:
            oid=f"{floor['building_id']}/floor/{floor['floor_no']}";polygon(oid,'GROUND_FLOOR',floor['geometry'],floor['z_bottom_m'])
            for core in floor['cores']:polygon(oid+'/core/'+core['id'],'GROUND_CORE',core['geometry'],floor['z_bottom_m'])
        parking=integration['evaluation'] if integration else None
        if parking:
            for f in parking['levels']:
                lid=f['id'];z=f['floor_z_m'];e=f['evaluation']
                polygon(lid+'/envelope','BASEMENT',e['display']['envelope'],z,lid)
                polygon(lid+'/walkway','WALKWAY',e['display']['walkway'],z,lid)
                for stall in e['stalls']:polygon(stall['id'],'STALL',stall['geometry'],z,lid,stall['integration_status'])
                for aisle in e['display']['aisles']:polygon(aisle['id'],'AISLE',aisle['geometry'],z,lid)
                for core in e['display']['cores']:polygon(lid+'/core/'+core['building_id']+'/'+core['id'],'BASEMENT_CORE',core['geometry'],z,lid)
                for reserved in f['structure']['reservations']:polygon(reserved['id'],'RESERVATION',reserved['geometry'],reserved['z_bottom_m'],lid)
                for key,kind in [('accesses','ACCESS'),('chargers','CHARGER')]:
                    for sid,g in e['display'][key].items():polygon(sid+'/'+kind,kind,g,z,lid)
            for slab in parking['slabs']:
                polygon(slab['id'],'SLAB',slab['geometry'],slab['z_top_m'],slab['level_id'])
                for opening in slab['openings']:polygon(opening['id'],'OPENING',opening['geometry'],slab['z_top_m'],slab['level_id'])
        if len({r['id'] for r in rows})!=len(rows):raise GeometryError('EXPORT_OBJECT_ID','출력 객체 ID가 중복됩니다.')
        unknown=['실제 대지·법규·도면·정수정책 검수 전','실제 법정 공급·구조 안전·확정 굴착량 미정']
        if not selection:unknown.append('선택한 지상 배치 없음. 사업경계·세대수·주차 수치를 생성하지 않음')
        if not integration:unknown.append('선택한 지하 통합 버전 없음')
        if historical:unknown.append('과거 입력 기록. 현재 조건으로 재검사한 결과가 아님')
        if a['excluded_records']:unknown.append('일부 과거 저장점은 원본DB에 보존하고 재개 파일에서 제외함. 제외 ID/원본문 해시/사유는 재개 파일에 기록')
        if a.get('history_metadata',{}).get('unlinked_recoveries'):unknown.append('대응 저장점이 없는 복구 감사 원문은 수동 과거 이력으로 보관함. 실행 가능한 저장점이나 최대 증명으로 사용하지 않음')
        unknown+=(ground or {}).get('unknown_reasons',[])+(parking or {}).get('unknown_reasons',[])
        # Data class/currentness and constraint verdict are independent axes.
        # A CONDITIONAL_TEST package must never conceal an already known FAIL.
        review=[]
        for scope,source in [('GROUND',ground),('PARKING',parking)]:
            if source is None:
                review.append({'scope':scope,'rule_id':'MISSING_INPUT','status':'UNKNOWN','reason':'선택한 '+scope+' 결과 없음'})
            else:
                review.extend({'scope':scope,**copy.deepcopy(c)} for c in source['checks'])
        if parking:
            ledger=parking['ledger']
            review.append({'scope':'PARKING','rule_id':'TEST_REQUIREMENT','status':ledger['test_requirement_status'],
                           'reason':'고정 지상 시험 요구와 지상 연결 모델 공급 대조. 실제 법정 공급 아님',
                           'required':ledger['test_required'],'provided':ledger['connected_model_verified_count'],
                           'shortage':ledger['test_shortage']})
            review.extend({'scope':'PARKING','rule_id':'QUOTA_'+q['kind'],**copy.deepcopy(q),
                           'reason':'종류별 시험 요구와 연결 모델 공급 대조'} for q in ledger['quotas'])
        states={c['status'] for c in review}
        model_review={'status':'FAIL' if 'FAIL' in states else 'UNKNOWN' if 'UNKNOWN' in states else 'PASS',
                      'basis':'FROZEN_HISTORY' if historical else 'INDEPENDENT_SOURCE_REINSPECTION' if selection else 'INPUT_STATUS_ONLY',
                      'checks':review,'actual_approval':False}
        summary={'format':'SITE_EXPORT_SUMMARY_V1','policy_version':EXPORT_POLICY,'created_at':now(),
          'project':{k:p[k] for k in ['id','name','input_address','revision','data_class']},
          'scope':data.scope,'status':'HISTORICAL_READ_ONLY' if historical else 'CONDITIONAL_TEST' if p['data_class']=='SYNTHETIC_TEST' else 'INCOMPLETE_REAL',
          'selection':{k:selection[k] for k in ['id','version','sha256']} if selection else None,
          'integration':{k:integration[k] for k in ['id','version','sha256']} if integration else None,
          'coordinate_reference':selection['site_reference'] if selection else {'coordinate_system':None,'unit':'m','axis_order':'xy','origin':None,'rotation_deg':None,'elevation_reference':'미정'},
          'ground_ledger':ground['ledger'] if ground else None,'parking_ledger':parking['ledger'] if parking else None,
          'ground_checks':ground['checks'] if ground else [],'parking_checks':parking['checks'] if parking else [],
          'model_review':model_review,
          'rule_reference_date':draft['context'].get('reference_date') if draft else None,'rules':draft,
          'incentive_comparison':{'legal_limit':None,'scenario':draft.get('scenario') if draft else None,'legal_limit_changed':False},
          'actual_site_verified':False,'actual_valid_parking_capacity':None,'structural_safety_status':'NOT_EVALUATED','excavation_volume_m3':None,
          'unknown_reasons':list(dict.fromkeys(unknown)),'scene':fixed_scene,'geometry_objects':rows,
          'parking_details':parking,'versions':{t:[{k:b[k] for k in ['id','version','revision','sha256'] if k in b} for b in records.values()] for t,records in by_table.items() if t!='projects'},
          'resume_archive_sha256':a['sha256'],'ifc_status':'NOT_IMPLEMENTED_FUTURE_SCOPE','optimality_claim':None,
          'reinspection':'FROZEN_HISTORY_ONLY' if historical else 'INDEPENDENT_SOURCE_REINSPECTION' if selection else 'INPUT_STATUS_ONLY'}
        privacy(summary,p['data_class']);summary['sha256']=canonical_hash(summary)
        if self.get(pid)['revision']!=data.expected_revision:raise ConflictError()
        return summary,a
