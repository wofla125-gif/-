import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .models import ProjectCreate, ProjectUpdate
from .geometry import GeometryError, canonical_hash, fingerprint
from .business_scope import business_scope
from .building_uses import effective_use


class ConflictError(Exception):
    pass


class ProjectStore:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS projects (id TEXT PRIMARY KEY, revision INTEGER NOT NULL, body TEXT NOT NULL)")
            db.execute('CREATE TABLE IF NOT EXISTS site_versions (id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id), version INTEGER NOT NULL, body TEXT NOT NULL, UNIQUE(project_id, version))')
            db.execute("CREATE TRIGGER IF NOT EXISTS site_versions_immutable_update BEFORE UPDATE ON site_versions BEGIN SELECT RAISE(ABORT, 'Immutable site version'); END")
            db.execute("CREATE TRIGGER IF NOT EXISTS site_versions_immutable_delete BEFORE DELETE ON site_versions BEGIN SELECT RAISE(ABORT, 'Immutable site version'); END")
            db.execute('CREATE TABLE IF NOT EXISTS rule_drafts (id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id), version INTEGER NOT NULL, body TEXT NOT NULL, UNIQUE(project_id, version))')
            for action in ('UPDATE', 'DELETE'):
                db.execute(f"CREATE TRIGGER IF NOT EXISTS rule_drafts_immutable_{action.lower()} BEFORE {action} ON rule_drafts BEGIN SELECT RAISE(ABORT, 'Immutable rule draft'); END")
            db.execute('CREATE TABLE IF NOT EXISTS template_versions (id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id), template_key TEXT NOT NULL, version INTEGER NOT NULL, body TEXT NOT NULL, UNIQUE(project_id, template_key, version))')
            for action in ('UPDATE', 'DELETE'):
                db.execute(f"CREATE TRIGGER IF NOT EXISTS template_versions_immutable_{action.lower()} BEFORE {action} ON template_versions BEGIN SELECT RAISE(ABORT, 'Immutable template'); END")
            db.execute('CREATE TABLE IF NOT EXISTS evaluation_versions (id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id), version INTEGER NOT NULL, body TEXT NOT NULL, UNIQUE(project_id, version))')
            for action in ('UPDATE','DELETE'):
                db.execute(f"CREATE TRIGGER IF NOT EXISTS evaluation_versions_immutable_{action.lower()} BEFORE {action} ON evaluation_versions BEGIN SELECT RAISE(ABORT, 'Immutable evaluation'); END")

        from .real_rules import initialize
        initialize(self)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.execute('PRAGMA foreign_keys=ON')
        try:
            with db:
                yield db
        finally:
            db.close()

    def list(self):
        with self.connect() as db:
            return [self.upgrade(json.loads(row[0])) for row in db.execute("SELECT body FROM projects ORDER BY rowid DESC")]

    def upgrade(self, project):
        # Read-time defaults preserve legacy files without an eager database rewrite.
        project.setdefault('data_class', 'REAL')
        project.setdefault('library', {'selected_version_ids': [], 'selection_sha256': None, 'integer_policy': None,
                                       'integer_policy_reason': '사용자 정수정책 결정 전. 비교 시험은 승인으로 승격하지 않음'})
        site = project['site']
        site.setdefault('boundary_version_id', None)
        site.setdefault('boundary_is_current', False)
        site.setdefault('boundary_status', 'NOT_CREATED')
        site.setdefault('gis_boundary_area_m2', None)
        project.setdefault('regulations', {'draft_id': None, 'is_current': False, 'status': 'NOT_CREATED',
                                         'context': {'reference_date': None, 'planned_use': None, 'approval_route': None}})
        scope = business_scope()
        project['business_scope'] = scope
        regulations = project['regulations']
        if not regulations['context'].get('planned_use'):
            regulations['context']['planned_use'] = effective_use(None)
            if regulations['draft_id']:
                self.stale_rules(project)
        if regulations['draft_id'] and regulations.get('scope_policy_version') != scope['policy_version']:
            regulations.update(is_current=False, status='STALE')
            project['regulatory_status'] = 'UNKNOWN'
        from .real_rules import attach
        attach(self, project)
        if project.get('planning_brief') or project.get('planning_versions'):
            from .planning import current_view
            current_view(project)
        return project

    def get(self, project_id):
        with self.connect() as db:
            row = db.execute("SELECT body FROM projects WHERE id=?", (project_id,)).fetchone()
        if row is None:
            raise KeyError(project_id)
        return self.upgrade(json.loads(row[0]))

    def new_project(self, data: ProjectCreate):
        now = datetime.now(timezone.utc).isoformat()
        project = {
            "id": str(uuid4()), "schema_version": "1.1", "revision": 1, "data_class": data.data_class,
            "name": data.name, "input_address": data.input_address,
            "created_at": now, "updated_at": now,
            "site": {"selected_parcel_ids": list(data.selected_parcel_ids), "selection_status": "DRAFT",
                     "project_boundary": None, "site_area_m2": None, "calculation_crs": None,
                     "unknown_reasons": {"project_boundary": "P02 사업경계 검증 전",
                                         "site_area_m2": "사업경계·좌표계 미확정",
                                         "calculation_crs": "P02 좌표계 검증 전"}},
            "regulatory_status": "UNKNOWN", "stage": "P01",
        }
        self.upgrade(project)
        from .building_uses import validate_use
        validate_use(data.planned_use)
        project['regulations']['context']['planned_use'] = effective_use(data.planned_use)
        return project

    def create(self, data: ProjectCreate):
        project = self.new_project(data)
        with self.connect() as db:
            db.execute("INSERT INTO projects VALUES (?, ?, ?)", (project["id"], 1, json.dumps(project, ensure_ascii=False)))
        return project

    def update(self, project_id, data: ProjectUpdate):
        project = self.get(project_id)
        old_use = project['regulations']['context'].get('planned_use')
        use_changed = 'planned_use' in data.model_fields_set and effective_use(data.planned_use) != old_use
        if use_changed:
            from .building_uses import validate_use
            validate_use(data.planned_use)
            project['regulations']['context']['planned_use'] = effective_use(data.planned_use)
        inputs_changed = project['input_address'] != data.input_address or set(project['site']['selected_parcel_ids']) != set(data.selected_parcel_ids)
        scope_withdrawn = data.project_scope_confirmed is False and project['site']['selection_status'] == 'SCOPE_CONFIRMED'
        scope_changed = data.project_scope_confirmed is not None and data.project_scope_confirmed != (project['site']['selection_status'] == 'SCOPE_CONFIRMED')
        if data.project_scope_confirmed and not data.selected_parcel_ids:
            raise GeometryError('SCOPE_WITHOUT_PARCELS', '사업범위 확인에는 하나 이상의 선택 필지가 필요합니다.')
        project.update(name=data.name, input_address=data.input_address,
                       updated_at=datetime.now(timezone.utc).isoformat(), revision=data.expected_revision + 1)
        # Only user selection identifiers are persisted. API geometries/points/labels are transient.
        project["site"]["selected_parcel_ids"] = data.selected_parcel_ids
        project['schema_version'] = '1.1'
        if (inputs_changed or scope_withdrawn) and project['site']['boundary_version_id']:
            project['site'].update(boundary_is_current=False, boundary_status='STALE', project_boundary=None,
                                   site_area_m2=None, gis_boundary_area_m2=None, calculation_crs=None, selection_status='DRAFT')
            project['site']['unknown_reasons'].update(project_boundary='사업범위 확인 철회 후 재검증 필요' if scope_withdrawn else '주소 또는 선택 필지 변경 후 재검증 필요',
                site_area_m2='입력 변경으로 법규 산정 면적 재검증 필요', calculation_crs='변경된 경계의 좌표계 재검증 필요')
        if inputs_changed or scope_withdrawn:
            project['site']['selection_status'] = 'DRAFT'
        if inputs_changed or scope_changed or use_changed:
            self.stale_rules(project)
        if data.project_scope_confirmed is not None:
            project['site']['selection_status'] = 'SCOPE_CONFIRMED' if data.project_scope_confirmed else 'DRAFT'
        with self.connect() as db:
            changed = db.execute("UPDATE projects SET revision=?, body=? WHERE id=? AND revision=?",
                                 (project["revision"], json.dumps(project, ensure_ascii=False), project_id, data.expected_revision))
            if changed.rowcount != 1:
                raise ConflictError()
        return self.get(project_id)

    def versions(self, project_id):
        self.get(project_id)
        with self.connect() as db:
            return [json.loads(row[0]) for row in db.execute('SELECT body FROM site_versions WHERE project_id=? ORDER BY version DESC', (project_id,))]

    def get_version(self, project_id, version_id):
        with self.connect() as db:
            row = db.execute('SELECT body FROM site_versions WHERE project_id=? AND id=?', (project_id, version_id)).fetchone()
        if row is None:
            raise KeyError(version_id)
        return json.loads(row[0])

    def save_boundary(self, project_id, expected_revision, result):
        if not result['retention']['can_persist']:
            raise GeometryError('RETENTION_BLOCKED', '이 입력은 일시 검토만 가능합니다. 보관이 허용된 원자료를 별도로 확보하세요.', 409)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT body FROM projects WHERE id=?', (project_id,)).fetchone()
            if row is None:
                raise KeyError(project_id)
            project = self.upgrade(json.loads(row[0]))
            if project['revision'] != expected_revision or fingerprint(project) != result['input_fingerprint']:
                raise ConflictError()
            version = db.execute('SELECT COALESCE(MAX(version), 0)+1 FROM site_versions WHERE project_id=?', (project_id,)).fetchone()[0]
            now = datetime.now(timezone.utc).isoformat()
            snapshot = json.loads(json.dumps(result, ensure_ascii=False, allow_nan=False))
            snapshot.update(id=str(uuid4()), project_id=project_id, version=version, created_at=now,
                            input_revision=expected_revision, data_class=project['data_class'])
            snapshot['sha256'] = canonical_hash(snapshot)
            db.execute('INSERT INTO site_versions VALUES (?, ?, ?, ?)', (snapshot['id'], project_id, version, json.dumps(snapshot, ensure_ascii=False, allow_nan=False)))
            ready = snapshot['status'] == 'GEOMETRY_REVIEWED'
            site = project['site']
            self.stale_rules(project)
            site.update(boundary_version_id=snapshot['id'], boundary_is_current=True, boundary_status=snapshot['status'],
                project_boundary=snapshot['calculation'] if ready else None,
                gis_boundary_area_m2=snapshot['areas']['boundary_m2'], calculation_crs=snapshot['calculation']['crs'],
                selection_status='SCOPE_CONFIRMED' if snapshot['scope_status'] == 'CONFIRMED' else 'DRAFT', site_area_m2=None)
            site['unknown_reasons'].update(project_boundary=None if ready else '사업 범위 또는 도로·제외 영역 검토 미완료',
                site_area_m2=snapshot['unknown_reasons']['regulatory_site_area_m2'], calculation_crs=None)
            project.update(schema_version='1.1', revision=expected_revision + 1, updated_at=now, stage='P02')
            db.execute('UPDATE projects SET revision=?, body=? WHERE id=?', (project['revision'], json.dumps(project, ensure_ascii=False, allow_nan=False), project_id))
        return {'project': self.get(project_id), 'boundary': snapshot}

    @staticmethod
    def stale_rules(project):
        if project['regulations']['draft_id']:
            project['regulations'].update(is_current=False, status='STALE')
        project['regulatory_status'] = 'UNKNOWN'

    def rule_drafts(self, project_id):
        self.get(project_id)
        with self.connect() as db:
            return [json.loads(row[0]) for row in db.execute('SELECT body FROM rule_drafts WHERE project_id=? ORDER BY version DESC', (project_id,))]

    def save_rule_draft(self, project_id, expected_revision, result):
        from .regulations import persistable_draft
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT body FROM projects WHERE id=?', (project_id,)).fetchone()
            if not row:
                raise KeyError(project_id)
            project = self.upgrade(json.loads(row[0]))
            if project['revision'] != expected_revision or fingerprint(project) != result['input_fingerprint'] or project['site']['boundary_version_id'] != result['boundary_version_id'] or result['business_scope'] != business_scope():
                raise ConflictError()
            snapshot = persistable_draft(result)
            version = db.execute('SELECT COALESCE(MAX(version), 0)+1 FROM rule_drafts WHERE project_id=?', (project_id,)).fetchone()[0]
            now = datetime.now(timezone.utc).isoformat()
            snapshot.update(id=str(uuid4()), version=version, project_id=project_id, data_class=project['data_class'],
                            input_revision=expected_revision, created_at=now)
            snapshot['sha256'] = canonical_hash(snapshot)
            db.execute('INSERT INTO rule_drafts VALUES (?, ?, ?, ?)', (snapshot['id'], project_id, version, json.dumps(snapshot, ensure_ascii=False, allow_nan=False)))
            project['regulations'] = {'draft_id': snapshot['id'], 'is_current': True, 'status': snapshot['status'],
                                      'context': snapshot['context'], 'scope_policy_version': snapshot['business_scope']['policy_version']}
            project.update(revision=expected_revision+1, stage='P03', updated_at=now, regulatory_status='UNKNOWN')
            db.execute('UPDATE projects SET revision=?, body=? WHERE id=?', (project['revision'], json.dumps(project, ensure_ascii=False, allow_nan=False), project_id))
        return {'project': self.get(project_id), 'draft': snapshot}

    def template_versions(self, project_id):
        self.get(project_id)
        with self.connect() as db:
            return [json.loads(row[0]) for row in db.execute('SELECT body FROM template_versions WHERE project_id=? ORDER BY rowid DESC', (project_id,))]

    def save_template(self, project_id, expected_revision, result):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT body FROM projects WHERE id=?', (project_id,)).fetchone()
            if row is None:
                raise KeyError(project_id)
            project = self.upgrade(json.loads(row[0]))
            if project['revision'] != expected_revision or canonical_hash(project['business_scope']) != result['project_scope_sha256']:
                raise ConflictError()
            if project['data_class'] != result['data_class']:
                raise GeometryError('LIBRARY_DATA_CLASS', '자료 구분이 프로젝트와 다릅니다.')
            version = db.execute('SELECT COALESCE(MAX(version),0)+1 FROM template_versions WHERE project_id=? AND template_key=?', (project_id, result['template_key'])).fetchone()[0]
            now = datetime.now(timezone.utc).isoformat()
            snapshot = json.loads(json.dumps(result, ensure_ascii=False, allow_nan=False))
            snapshot.update(id=str(uuid4()), project_id=project_id, version=version, created_at=now, input_revision=expected_revision)
            snapshot['sha256'] = canonical_hash(snapshot)
            db.execute('INSERT INTO template_versions VALUES (?,?,?,?,?)', (snapshot['id'], project_id, result['template_key'], version, json.dumps(snapshot, ensure_ascii=False, allow_nan=False)))
            project.update(revision=expected_revision+1, updated_at=now, stage='P04')
            db.execute('UPDATE projects SET revision=?,body=? WHERE id=?', (project['revision'], json.dumps(project, ensure_ascii=False, allow_nan=False), project_id))
        return {'project': project, 'template': snapshot}

    def select_templates(self, project_id, data):
        ids = data.version_ids
        if len(ids) != len(set(ids)):
            raise GeometryError('DUPLICATE_TEMPLATE_SELECTION', '같은 주동 버전을 두 번 선택할 수 없습니다.')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT body FROM projects WHERE id=?', (project_id,)).fetchone()
            if row is None:
                raise KeyError(project_id)
            project = self.upgrade(json.loads(row[0]))
            if project['revision'] != data.expected_revision:
                raise ConflictError()
            selected = []
            for version_id in ids:
                row = db.execute('SELECT body FROM template_versions WHERE project_id=? AND id=?', (project_id, version_id)).fetchone()
                if not row:
                    raise GeometryError('LIBRARY_SELECTION', '현재 프로젝트에 저장한 주동 버전만 선택하세요.')
                template = json.loads(row[0])
                if template['data_class'] != project['data_class'] or not template['can_use_for_geometry_generation']:
                    raise GeometryError('LIBRARY_INCOMPLETE', '실제·시험 구분이 맞고 기하 자료 검토가 끝난 주동만 선택할 수 있습니다.')
                selected.append(template)
            if len({t['template_key'] for t in selected}) != len(selected):
                raise GeometryError('LIBRARY_VERSION_SELECTION', '같은 주동 키에서는 사용할 버전 하나를 선택하세요.')
            project['library'].update(selected_version_ids=ids,
                selection_sha256=canonical_hash(sorted((t['id'], t['sha256']) for t in selected)))
            project.update(revision=data.expected_revision+1, updated_at=datetime.now(timezone.utc).isoformat(), stage='P04')
            db.execute('UPDATE projects SET revision=?,body=? WHERE id=?', (project['revision'], json.dumps(project, ensure_ascii=False, allow_nan=False), project_id))
        return self.get(project_id)

    def evaluations(self, project_id):
        from .evaluation import dependencies, POLICY as EVALUATION_POLICY
        project=self.get(project_id)
        current=canonical_hash(dependencies(project))
        with self.connect() as db:
            rows=[json.loads(r[0]) for r in db.execute('SELECT body FROM evaluation_versions WHERE project_id=? ORDER BY version DESC',(project_id,))]
        plan_current=project.get('planning_brief',{}).get('is_current') is not False
        return [{**row,'is_current':plan_current and row['dependencies_sha256']==current and row['policy']==EVALUATION_POLICY} for row in rows]

    def save_evaluation(self, project_id, expected_revision, result):
        from .evaluation import dependencies, POLICY as EVALUATION_POLICY
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT body FROM projects WHERE id=?',(project_id,)).fetchone()
            if row is None: raise KeyError(project_id)
            project=self.upgrade(json.loads(row[0]))
            if project['revision']!=expected_revision or canonical_hash(dependencies(project))!=result['dependencies_sha256'] or result['policy']!=EVALUATION_POLICY:
                raise ConflictError()
            if result['data_class']!=project['data_class']:
                raise GeometryError('EVALUATION_CLASS','평가 자료 구분이 프로젝트와 다릅니다.')
            version=db.execute('SELECT COALESCE(MAX(version),0)+1 FROM evaluation_versions WHERE project_id=?',(project_id,)).fetchone()[0]
            now=datetime.now(timezone.utc).isoformat()
            snapshot=json.loads(json.dumps(result,ensure_ascii=False,allow_nan=False))
            snapshot.update(id=str(uuid4()),project_id=project_id,version=version,created_at=now,input_revision=expected_revision)
            snapshot['sha256']=canonical_hash(snapshot)
            db.execute('INSERT INTO evaluation_versions VALUES (?,?,?,?)',(snapshot['id'],project_id,version,json.dumps(snapshot,ensure_ascii=False,allow_nan=False)))
            project.update(revision=expected_revision+1,stage='P05',updated_at=now)
            db.execute('UPDATE projects SET revision=?,body=? WHERE id=?',(project['revision'],json.dumps(project,ensure_ascii=False,allow_nan=False),project_id))
        return {'project':project,'evaluation':{**snapshot,'is_current':True}}
