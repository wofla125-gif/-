import json
import os
import sqlite3
import asyncio
import io,zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .models import ProjectCreate, ProjectUpdate, BoundaryInput
from .geometry import GeometryError, POLICY, CALC, evaluate_boundary
from .store import ConflictError, ProjectStore
from .vworld import ProviderError, VWorld
from .law_sources import OfficialSources
from .regulations import RuleDraftInput, Scenario, build_draft, scenario_result, source_review, LegalContext
from .building_library import TemplateInput, LibrarySelection, MixCheck, evaluate_template, mix_result
from .evaluation import EvaluationInput, evaluate
from .search_store import SearchStore
from .layout_search import SearchInput, SearchStep, SearchControl
from .worker_store import WorkerStore, JobCommand, SelectCandidate
from .layout_worker import supervise
from .export_store import ExportStore,ExportInput,ResumeInput
from .project_archive import validate as validate_resume
from .parking_models import ParkingContextInput,GenerateInput,PlanInput
from .multilevel_models import IntegrationInput
from .trial_layout import TrialLayoutInput, preview as preview_trial_layout
from .real_rules import RuleSetInput
from .layout_handoff import SendRequest
from . import site_yield
from .parking_auto import AutoParkingInput
from .integration_auto import AutoIntegrationInput
from .parking_circulation import CirculationInput
from .parking_handoff import HandoffInput
from .legal_resolution_service import ResolutionRequest, VERSION as LEGAL_RESOLUTION_VERSION, PROGRESS_VERSION as LEGAL_PROGRESS_VERSION

ROOT = Path(__file__).resolve().parents[1]


def create_app(db_path=None, provider=None, legal_provider=None, planning_provider=None):
    from . import desktop_accounts
    @asynccontextmanager
    async def lifespan(app):
        task=asyncio.create_task(supervise(store))
        yield
        task.cancel()
        try:await task
        except asyncio.CancelledError:pass
        desktop_accounts.shutdown()
    app = FastAPI(title="규모검토 · P10", docs_url=None, redoc_url=None,lifespan=lifespan)
    app.include_router(desktop_accounts.router)
    app.include_router(desktop_accounts.settings_router)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])
    store = ExportStore(Path(db_path or os.environ.get("SITE_APP_DB", ROOT / "data/projects.sqlite3")))
    source = provider or VWorld(os.environ.get("VWORLD_API_KEY", ""), os.environ.get("VWORLD_DOMAIN", "http://127.0.0.1:8765"))
    from .korean_law_mcp import KoreanLawMCP, EXPECTED_VERSION as LAW_MCP_VERSION
    laws = legal_provider or OfficialSources(os.environ.get('LAW_API_OC', ''),
        mcp=KoreanLawMCP(api_key=os.environ.get('KOREAN_LAW_MCP_API_KEY','')) if os.environ.get('SITE_LAW_MCP_ENABLED','1')=='1' else None)
    if desktop_accounts.enabled():
        from .desktop_provider_settings import create_provider_settings_router
        def provider_settings():
            return {'map_key':source.key, 'law_key':getattr(getattr(laws,'mcp',None),'api_key',''), 'domain':source.domain}
        def apply_provider_settings(values):
            source.key, source.domain = values['map_key'], values['domain']
            if getattr(laws,'mcp',None) is None:
                laws.mcp = KoreanLawMCP(api_key=values['law_key'])
            else:
                laws.mcp.api_key = values['law_key']
            laws.configured = bool(laws._oc) or laws.mcp is not None
        key_path = Path(os.environ['SITE_DESKTOP_DATA']).parent / 'api-keys.dpapi'
        app.include_router(create_provider_settings_router(settings_path=key_path,
            token=os.environ['SITE_DESKTOP_TOKEN'], get_settings=provider_settings, apply_settings=apply_provider_settings))
    from .planning import OpenAIPlanner, PlanningRequest, analyze, inputs_for
    planner = planning_provider or OpenAIPlanner()

    @app.get('/api/site-yield/stamps')
    def yield_stamps():
        return site_yield.stamps()

    @app.get('/site-yield/view.js')
    def yield_view():
        return FileResponse(site_yield.ENGINE/'layout/static/cad-search-view.js', media_type='application/javascript')

    @app.post('/api/projects/{project_id}/site-yield')
    def site_yield_preview(project_id: str, data: site_yield.YieldRequest):
        return site_yield.calculate(store, source, project_id, data)

    @app.get('/api/projects/{project_id}/layout-handoff')
    def layout_handoff(project_id: str, expected_revision: int, reference_date: str = Query(pattern=r'^\d{4}-\d{2}-\d{2}$')):
        from .layout_handoff import prepare
        return prepare(store, project_id, expected_revision, reference_date)

    @app.post('/api/projects/{project_id}/layout-handoff')
    def send_layout_handoff(project_id: str, data: SendRequest):
        from .layout_handoff import send
        return send(store, project_id, data)

    @app.get('/api/projects/{project_id}/real-rules')
    def real_rules_status(project_id:str):
        p=store.get(project_id)
        return {'rules':p.get('real_rules'),'binding':p.get('real_rule_binding'),
                'is_current':bool(p.get('real_rules')),'schema':RuleSetInput.model_json_schema()}

    @app.post('/api/projects/{project_id}/real-rules/preview')
    def real_rules_preview(project_id:str,data:RuleSetInput):
        from .real_rules import preview
        return preview(store.get(project_id),data)

    @app.post('/api/projects/{project_id}/real-rules',status_code=201)
    def real_rules_save(project_id:str,data:RuleSetInput):
        from .real_rules import save
        return save(store,project_id,data)

    @app.get('/api/ai/status')
    def ai_status():
        return planner.status()

    @app.get('/api/projects/{project_id}/planning')
    def planning_status(project_id: str):
        project = store.get(project_id)
        inputs = inputs_for(store, project)
        brief = project.get('planning_brief')
        from .geometry import canonical_hash
        snapshot = brief.get('input', {}).get('design_feedback') if brief else None
        return {'brief': brief, 'inputs': inputs, 'provider': planner.status(),
                'feedback_is_current': canonical_hash(snapshot) == canonical_hash(inputs['design_feedback']) if snapshot is not None else None,
                'feedback_freshness_reason': '분석 뒤 새로 선택한 지상·검사 결과가 있으면 피드백 재분석이 필요합니다. 수치 계획조건의 현재성과 별도 표시합니다.'}

    @app.post('/api/projects/{project_id}/planning/assist')
    def planning_assist(project_id: str, data: PlanningRequest):
        return analyze(store, project_id, data, planner, legal_provider=laws)

    @app.post('/api/projects/{project_id}/planning/published')
    def planning_published(project_id: str, data: PlanningRequest):
        return analyze(store, project_id, data, published=True, legal_provider=laws)

    @app.post('/api/projects/{project_id}/planning/prepare')
    def planning_prepare(project_id: str, data: PlanningRequest):
        return analyze(store, project_id, data, prepare=True, legal_provider=laws)

    @app.post('/api/projects/{project_id}/legal-resolution')
    def legal_resolution(project_id: str, data: ResolutionRequest):
        from .legal_resolution_service import resolve
        return resolve(store, laws, project_id, data)

    @app.post('/api/projects/{project_id}/legal-resolution/stream')
    def legal_resolution_stream(project_id: str, data: ResolutionRequest):
        from .legal_resolution_stream import stream_response
        return stream_response(store, laws, project_id, data)

    @app.get('/api/projects/{project_id}/planning/design-readiness')
    def design_readiness(project_id:str):
        from .design_readiness import inspect
        return inspect(store.get(project_id),store.template_versions(project_id))

    @app.middleware("http")
    async def local_requests(request: Request, call_next):
        if desktop_accounts.enabled():
            import hmac
            if not hmac.compare_digest(request.headers.get('x-site-desktop', '').encode(), os.environ['SITE_DESKTOP_TOKEN'].encode()):
                return JSONResponse({'code':'DESKTOP_ONLY','message':'규모검토 프로그램에서 열어 주세요.'}, status_code=403)
        length = request.headers.get('content-length', '0')
        limit=34*1024*1024 if request.url.path in ['/api/resume/inspect','/api/resume/import'] else 2_000_000
        if not length.isdecimal() or int(length) > limit:
            return JSONResponse({'code': 'INPUT_SIZE', 'message': '입력 파일의 크기 한도를 초과했습니다.'}, status_code=413)
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            return JSONResponse({"code": "ORIGIN_DENIED", "message": "현재 앱에서 다시 요청하세요."}, status_code=403)
        response = await call_next(request)
        frame='SAMEORIGIN' if '/exports/' in request.url.path and '/preview/' in request.url.path else 'DENY'
        response.headers.update({"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                                 "Referrer-Policy": "no-referrer", "X-Frame-Options": frame})
        return response

    @app.exception_handler(ProviderError)
    async def provider_error(request, exc):
        return JSONResponse({"code": exc.code, "message": exc.message}, status_code=exc.status, headers={"Cache-Control": "no-store"})

    @app.exception_handler(GeometryError)
    async def geometry_error(request, exc):
        return JSONResponse({'code': exc.code, 'message': exc.message}, status_code=exc.status, headers={'Cache-Control': 'no-store'})

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request, exc):
        # Do not echo input values, which might accidentally include a credential.
        return JSONResponse({"code": "INVALID_INPUT", "message": "입력 형식·길이·필수 항목을 확인하세요."}, status_code=422)

    @app.exception_handler(KeyError)
    async def missing(request, exc):
        return JSONResponse({"code": "NOT_FOUND", "message": "프로젝트를 찾지 못했습니다."}, status_code=404)

    @app.exception_handler(ConflictError)
    async def conflict(request, exc):
        return JSONResponse({"code": "REVISION_CONFLICT", "message": "다른 창에서 수정됐습니다. 프로젝트를 다시 열어 변경 내용을 확인하세요."}, status_code=409)

    @app.exception_handler(sqlite3.Error)
    async def storage_error(request, exc):
        return JSONResponse({"code": "STORAGE_ERROR", "message": "저장에 실패했습니다. 디스크 공간과 파일 권한을 확인한 뒤 다시 시도하세요."}, status_code=503)

    @app.get("/api/status")
    def status():
        baseline = json.loads((ROOT / "config/project-baseline.json").read_text(encoding="utf-8"))
        return {"stage": "P10", "provider_configured": bool(source.key), 'law_api_configured': laws.configured,
                'desktop_accounts': desktop_accounts.enabled(),
                'supports_parcel_only_project': True,
                'parcel_legal_flow_version': 'parcel-eum-1',
                'planning_flow_version': 'planning-improvement-1',
                'automatic_domain_flow_version': 'automatic-domain-1',
                'transient_trial_version': 'transient-trial-3',
                'architectural_plan_version': 'architectural-plan-1',
                'parcel_viewport_version': 'viewport-1',
                'legal_interpretation_flow_version': 'pure-statute-interpretation-1',
                'parking_comparison_flow_version': 'parking-comparison-resume-1',
                'real_connection_version':'real-conditional-connection-2',
                'automatic_integration_version':'saved-single-level-connection-1',
                'circulation_proposal_version':'missing-circulation-proposal-1',
                'parking_handoff_version':'parking-handoff-1',
                'design_readiness_version':'site-rules-before-layout-1',
                'legal_resolution_version':LEGAL_RESOLUTION_VERSION,
                'legal_progress_version':LEGAL_PROGRESS_VERSION,
                'law_mcp_version':LAW_MCP_VERSION if getattr(laws,'mcp',None) else None,
                'law_mcp_user_key_configured':bool(getattr(getattr(laws,'mcp',None),'api_key','')),
                'law_collection_transport':'KOREAN_LAW_MCP' if getattr(laws,'mcp',None) else 'DIRECT_OR_INJECTED',
                'evidence_hierarchy_flow_version': 'district-first-evidence-1',
                "default_address": "", "baseline_id": baseline["baseline_id"],
                "retention": "TRANSIENT_ONLY", 'development_scope': baseline['development_scope']}

    @app.get("/api/projects")
    def projects():
        return store.list()

    @app.post('/api/reference-sites/{key}/projects')
    def install_reference_site(key: Literal['wangsuk-a2']):
        from .reference_sites import install
        return install(store, key)

    @app.get('/api/projects/{project_id}/workflow')
    def workflow(project_id:str):
        from .workflow import overview
        return overview(store,project_id)

    @app.post('/api/projects/{project_id}/exports/summary')
    def output_summary(project_id:str,data:ExportInput):return store.export_summary(project_id,data)[0]

    @app.post('/api/projects/{project_id}/exports',status_code=201)
    def output_package(project_id:str,data:ExportInput):return store.create_export(project_id,data)

    @app.get('/api/projects/{project_id}/exports')
    def output_versions(project_id:str):return store.export_versions(project_id)

    @app.get('/api/projects/{project_id}/exports/{version_id}/package')
    def output_file(project_id:str,version_id:str):
        body,record=store.export_bytes(project_id,version_id)
        return Response(body,media_type='application/zip',headers={'Content-Disposition':'attachment; filename="site-planning-package.zip"','X-Summary-SHA256':record['summary']['sha256']})

    @app.get('/api/projects/{project_id}/exports/{version_id}')
    def output_version(project_id:str,version_id:str):return store.export_record(project_id,version_id)

    @app.get('/api/projects/{project_id}/exports/{version_id}/preview/{view}')
    def output_preview(project_id:str,version_id:str,view:Literal['report','mass']):
        body,_=store.export_bytes(project_id,version_id)
        with zipfile.ZipFile(io.BytesIO(body)) as z:page=z.read(view+'.html')
        return Response(page,media_type='text/html',headers={'Content-Security-Policy':"sandbox allow-scripts; default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"})

    @app.get('/api/projects/{project_id}/resume')
    def resume_file(project_id:str):return store.resume_archive(project_id)

    @app.post('/api/resume/inspect')
    def inspect_resume(data:ResumeInput):return validate_resume(data.archive,data.expected_data_class)

    @app.post('/api/resume/import',status_code=201)
    def import_resume(data:ResumeInput):return store.restore_archive(data)

    @app.post("/api/projects", status_code=201)
    def create(data: ProjectCreate):
        return store.create(data)

    @app.get("/api/projects/{project_id}")
    def get(project_id: str):
        return store.get(project_id)

    @app.put("/api/projects/{project_id}")
    def update(project_id: str, data: ProjectUpdate):
        return store.update(project_id, data)

    @app.get('/api/geometry-policy')
    def geometry_policy():
        return {'policy': POLICY, 'crs_name': CALC.name, 'crs_area': CALC.area_of_use.name,
                'crs_area_bounds': CALC.area_of_use.bounds, 'retention': 'VWorld 조회 도형은 일시 검토만 가능'}

    @app.post('/api/projects/{project_id}/site/preview')
    def preview_boundary(project_id: str, data: BoundaryInput):
        return evaluate_boundary(data, store.get(project_id))

    @app.post('/api/projects/{project_id}/trial-layout')
    def trial_layout(project_id: str, data: TrialLayoutInput):
        project = store.get(project_id)
        result = preview_trial_layout(data, project)
        if store.get(project_id)['revision'] != project['revision']:
            raise ConflictError()
        return result

    @app.post('/api/projects/{project_id}/site/versions', status_code=201)
    def save_boundary(project_id: str, data: BoundaryInput):
        result = evaluate_boundary(data, store.get(project_id))
        return store.save_boundary(project_id, data.expected_revision, result)

    @app.get('/api/projects/{project_id}/site/versions')
    def list_boundaries(project_id: str):
        return store.versions(project_id)

    @app.get('/api/projects/{project_id}/site/versions/{version_id}')
    def get_boundary(project_id: str, version_id: str):
        return store.get_version(project_id, version_id)

    @app.get('/api/legal/search')
    def legal_search(provider: Literal['EUM', 'LAW', 'ORDIN'], q: str = Query(min_length=2, max_length=150),
                     page: int = Query(default=1, ge=1, le=10000), region: str | None = Query(default=None, pattern=r'^[0-9]{5}$')):
        return laws.search(provider, q.strip(), page, region)

    @app.get('/api/legal/parcels/{pnu}')
    def parcel_sheet(pnu: str):
        return laws.parcel_sheet(pnu)

    @app.get('/api/legal/parcels/{pnu}/materials')
    def parcel_materials(pnu: str, kind: Literal['regulations', 'notices'] = 'regulations'):
        from .parcel_laws import collect_materials
        return collect_materials(laws, laws.parcel_sheet(pnu), kind)

    @app.get('/api/legal/sources/{provider}/{record_id}')
    def legal_detail(provider: Literal['EUM', 'EUM_ZONE', 'LAW', 'ORDIN'], record_id: str, reference_date: str | None = None, article: str | None = Query(default=None,max_length=30)):
        from .regulations import SourceChoice
        from pydantic import ValidationError
        try:
            choice = SourceChoice(provider=provider, record_id=record_id)
            context = LegalContext(reference_date=reference_date)
        except ValidationError:
            raise GeometryError('INVALID_INPUT', '자료 식별자·기준일을 확인하세요.') from None
        if article and provider in ('LAW','ORDIN') and getattr(laws,'mcp',None) is not None:
            return source_review(laws.mcp.detail(provider,record_id,article,reference_date),context)
        return source_review(laws.detail(choice.provider, choice.record_id), context)

    @app.post('/api/legal/scenario')
    def incentive_scenario(data: Scenario):
        return scenario_result(data)

    @app.get('/api/projects/{project_id}/rules/drafts')
    def rule_drafts(project_id: str):
        return store.rule_drafts(project_id)

    def draft_for(project_id, data):
        project = store.get(project_id)
        if project['revision'] != data.expected_revision:
            raise ConflictError()
        return build_draft(data, project, laws)

    @app.post('/api/projects/{project_id}/rules/preview')
    def preview_rules(project_id: str, data: RuleDraftInput):
        return draft_for(project_id, data)

    @app.post('/api/projects/{project_id}/rules/drafts', status_code=201)
    def save_rules(project_id: str, data: RuleDraftInput):
        return store.save_rule_draft(project_id, data.expected_revision, draft_for(project_id, data))

    def template_for(project_id, data):
        p = store.get(project_id)
        if p['revision'] != data.expected_revision:
            raise ConflictError()
        return evaluate_template(data, p)

    @app.get('/api/projects/{project_id}/library/versions')
    def template_versions(project_id: str):
        return store.template_versions(project_id)

    @app.get('/api/library/schema')
    def library_schema():
        return TemplateInput.model_json_schema()

    @app.post('/api/projects/{project_id}/library/preview')
    def preview_template(project_id: str, data: TemplateInput):
        return template_for(project_id, data)

    @app.post('/api/projects/{project_id}/library/versions', status_code=201)
    def save_template(project_id: str, data: TemplateInput):
        return store.save_template(project_id, data.expected_revision, template_for(project_id, data))

    @app.put('/api/projects/{project_id}/library/selection')
    def select_templates(project_id: str, data: LibrarySelection):
        return store.select_templates(project_id, data)

    @app.post('/api/projects/{project_id}/library/mix-check')
    def check_mix(project_id: str, data: MixCheck):
        project = store.get(project_id)
        brief = project.get('planning_brief')
        if brief:
            if not brief.get('is_current'):
                raise GeometryError('STALE_PLANNING', '입력이 바뀌었습니다. 대지별 계획 조건을 다시 생성하세요.', 409)
            from .building_library import planning_conditions
            conditions = planning_conditions(project)
            data = MixCheck(selections=data.selections, policy=conditions.mix_policy, targets=conditions.mix_targets,
                            tolerance_percentage_points=conditions.mix_tolerance_percentage_points, require_targets=True)
        result = mix_result(store.template_versions(project_id), data)
        if brief:
            result['planning_brief_id'] = brief['id']
            result['note'] = '현재 대지의 조건부 계획 구성 비교. 법규·면적·배치 적합 판정은 독립 평가를 따릅니다.'
        return result

    @app.get('/api/evaluation/schema')
    def evaluation_schema():
        return EvaluationInput.model_json_schema()

    @app.get('/api/projects/{project_id}/evaluations/test-example')
    def test_evaluation_example(project_id:str):
        p=store.get(project_id)
        if p['data_class']!='SYNTHETIC_TEST': raise GeometryError('TEST_CONTEXT_REAL','실제 프로젝트에는 합성 시험 조건을 넣을 수 없습니다.')
        rows={v['template_key']:v for v in store.template_versions(project_id) if v['id'] in p['library']['selected_version_ids']}
        if not {'test59_pair','test84_pair'}<=set(rows): raise GeometryError('TEST_LIBRARY_MISSING','시험 팩 59형·84형 주동 버전을 먼저 선택하세요.')
        return {'candidate_key':'p05_test_candidate','name':'SYNTHETIC_TEST 3:7 배치 독립 평가','data_class':'SYNTHETIC_TEST','unit':'m','axis_order':'xy',
                'placements':[{'id':f'b{i+1}','template_version_id':rows['test59_pair' if i<3 else 'test84_pair']['id'],
                               'x_m':float(10+(i%5)*65),'y_m':float(20+(i//5)*50),'rotation_deg':0,'base_elevation_m':0} for i in range(10)],
                'test_context':json.loads((ROOT/'app/static/evaluation-test-context.json').read_text(encoding='utf-8')),
                'change_reason':'직접 작성한 시험 대지·가정 기준의 독립 평가. 실제 필지와 관계없음'}

    def evaluation_for(project_id,data):
        p=store.get(project_id)
        if p['revision']!=data.expected_revision: raise ConflictError()
        boundary=store.get_version(project_id,p['site']['boundary_version_id']) if p['site']['boundary_version_id'] else None
        return evaluate(data,p,store.template_versions(project_id),boundary)

    @app.post('/api/projects/{project_id}/evaluations/preview')
    def preview_evaluation(project_id:str,data:EvaluationInput):
        return evaluation_for(project_id,data)

    @app.post('/api/projects/{project_id}/evaluations/versions',status_code=201)
    def save_evaluation(project_id:str,data:EvaluationInput):
        return store.save_evaluation(project_id,data.expected_revision,evaluation_for(project_id,data))

    @app.get('/api/projects/{project_id}/evaluations/versions')
    def evaluation_versions(project_id:str):
        return store.evaluations(project_id)

    @app.get('/api/layout-search/schema')
    def search_schema():return SearchInput.model_json_schema()

    @app.get('/api/projects/{project_id}/layout-search/test-example')
    def search_example(project_id:str):
        p=store.get(project_id)
        if p['data_class']!='SYNTHETIC_TEST':raise GeometryError('TEST_CONTEXT_REAL','실제 프로젝트에는 합성 탐색 범위를 넣지 않습니다.')
        d=json.loads((ROOT/'app/static/search-test-domain.json').read_text(encoding='utf-8'))
        keys=d.pop('template_keys');rows={v['template_key']:v for v in store.template_versions(project_id) if v['id'] in p['library']['selected_version_ids']}
        if not {'test59_pair','test84_pair'}<=set(rows):raise GeometryError('TEST_LIBRARY_MISSING','등록한 59형·84형 시험 주동을 먼저 선택하세요.')
        d['template_version_ids']=[rows[k]['id'] for k in keys if k in rows]
        return d

    @app.post('/api/projects/{project_id}/layout-search/runs',status_code=201)
    def create_search(project_id:str,data:SearchInput):return store.create_search(project_id,data)

    @app.get('/api/projects/{project_id}/layout-search/runs')
    def list_searches(project_id:str):return store.search_runs(project_id)

    @app.get('/api/projects/{project_id}/layout-search/runs/{run_id}')
    def get_search(project_id:str,run_id:str):return store.get_search(project_id,run_id)

    @app.post('/api/projects/{project_id}/layout-search/runs/{run_id}/step')
    def step_search(project_id:str,run_id:str,data:SearchStep):return store.step_search(project_id,run_id,data)

    @app.post('/api/projects/{project_id}/layout-search/runs/{run_id}/control')
    def control_search(project_id:str,run_id:str,data:SearchControl):return store.control_search(project_id,run_id,data)

    @app.get('/api/projects/{project_id}/layout-search/runs/{run_id}/candidates/{key}')
    def inspect_search_candidate(project_id:str,run_id:str,key:str):return store.search_candidate(project_id,run_id,key)

    @app.get('/api/projects/{project_id}/layout-search/runs/{run_id}/job')
    def get_job(project_id:str,run_id:str):return store.get_job(project_id,run_id)

    @app.post('/api/projects/{project_id}/layout-search/runs/{run_id}/job')
    def command_job(project_id:str,run_id:str,data:JobCommand):return store.command_job(project_id,run_id,data)

    @app.get('/api/projects/{project_id}/layout-search/runs/{run_id}/candidates/{key}/detail')
    def candidate_detail(project_id:str,run_id:str,key:str):return store.candidate_detail(project_id,run_id,key)

    @app.post('/api/projects/{project_id}/layout-search/runs/{run_id}/candidates/{key}/select',status_code=201)
    def select_candidate(project_id:str,run_id:str,key:str,data:SelectCandidate):return store.select_candidate(project_id,run_id,key,data)

    @app.get('/api/projects/{project_id}/selected-layouts')
    def selections(project_id:str):return store.selections(project_id)

    @app.get('/api/projects/{project_id}/selected-layouts/{selection_id}')
    def selection(project_id:str,selection_id:str):return store.get_selection(project_id,selection_id)

    @app.get('/api/parking/schema')
    def parking_schema():return {'context':ParkingContextInput.model_json_schema(),'generate':GenerateInput.model_json_schema(),'plan':PlanInput.model_json_schema()}

    @app.get('/api/projects/{project_id}/parking/test-example')
    def parking_example(project_id:str):
        from .parking_example import example
        p=store.get(project_id)
        if p['data_class']!='SYNTHETIC_TEST':raise GeometryError('TEST_CONTEXT_REAL','시험 주차 입력은 시험 프로젝트에서만 사용하세요.')
        if not p.get('selected_layout'):raise GeometryError('GROUND_SELECTION_REQUIRED','후보 비교에서 지상 선택 버전을 먼저 고정하세요.',409)
        _,s=store._selection(project_id,p['selected_layout']['id'])
        return example(p,s)

    @app.post('/api/projects/{project_id}/parking/contexts',status_code=201)
    def save_parking_context(project_id:str,data:ParkingContextInput):return store.save_parking_context(project_id,data)

    @app.get('/api/projects/{project_id}/parking/contexts')
    def parking_contexts(project_id:str):return store.parking_contexts(project_id)

    @app.get('/api/projects/{project_id}/parking/contexts/{version_id}')
    def parking_context(project_id:str,version_id:str):return store.parking_context(project_id,version_id)

    @app.post('/api/projects/{project_id}/parking/generate')
    def generate_parking(project_id:str,data:GenerateInput):return store.generate_parking(project_id,data)

    @app.post('/api/projects/{project_id}/parking/auto-generate')
    def auto_generate_parking(project_id:str,data:AutoParkingInput):
        from .parking_auto import generate
        return generate(store,project_id,data)

    from .parking_explore import ExploreInput, explore

    @app.post('/api/projects/{project_id}/parking/explore')
    def explore_parking(project_id:str,data:ExploreInput):return explore(store,project_id,data)

    from . import parking_exploration as comparisons

    @app.post('/api/projects/{project_id}/parking/comparisons',status_code=201)
    def start_parking_comparison(project_id:str,data:comparisons.StartInput):return comparisons.start(store,project_id,data)

    @app.get('/api/projects/{project_id}/parking/comparisons')
    def parking_comparisons(project_id:str):return comparisons.listing(store,project_id)

    @app.get('/api/projects/{project_id}/parking/comparisons/{run_id}')
    def parking_comparison(project_id:str,run_id:str):return comparisons.view(store,project_id,run_id)

    @app.post('/api/projects/{project_id}/parking/comparisons/{run_id}/step')
    def step_parking_comparison(project_id:str,run_id:str,data:comparisons.StepInput):return comparisons.step(store,project_id,run_id,data)

    @app.post('/api/projects/{project_id}/parking/comparisons/{run_id}/control')
    def control_parking_comparison(project_id:str,run_id:str,data:comparisons.ControlInput):return comparisons.command(store,project_id,run_id,data)

    @app.post('/api/projects/{project_id}/parking/comparisons/{run_id}/candidates/{index}/reinspect')
    def reinspect_parking_comparison(project_id:str,run_id:str,index:int):return comparisons.reinspect(store,project_id,run_id,index)

    @app.post('/api/projects/{project_id}/parking/preview')
    def preview_parking(project_id:str,data:PlanInput):return store.preview_parking(project_id,data)

    @app.get('/api/projects/{project_id}/parking/handoff')
    def parking_handoff(project_id:str,context_id:str|None=None):
        from .parking_handoff import inspect
        return inspect(store,project_id,context_id)

    @app.post('/api/projects/{project_id}/parking/prepare-alternative')
    def prepare_parking_alternative(project_id:str,data:HandoffInput):
        from .parking_handoff import prepare
        return prepare(store,project_id,data)

    @app.post('/api/projects/{project_id}/parking/prepare-circulation')
    def prepare_circulation(project_id:str,data:CirculationInput):
        from .parking_circulation import preview
        return preview(store,project_id,data)

    @app.post('/api/projects/{project_id}/parking/plans',status_code=201)
    def save_parking_plan(project_id:str,data:PlanInput):return store.save_parking_plan(project_id,data)

    @app.get('/api/projects/{project_id}/parking/plans')
    def parking_plans(project_id:str):return store.parking_plans(project_id)

    @app.get('/api/projects/{project_id}/parking/plans/{version_id}')
    def parking_plan(project_id:str,version_id:str):return store.parking_plan(project_id,version_id)

    @app.get('/api/integration/schema')
    def integration_schema():return IntegrationInput.model_json_schema()

    @app.get('/api/projects/{project_id}/integration/test-example')
    def integration_example(project_id:str,context_id:str,context_sha256:str):
        from .multilevel_example import example
        p=store.get(project_id)
        if p['data_class']!='SYNTHETIC_TEST':raise GeometryError('TEST_CONTEXT_REAL','통합 시험 입력은 시험 프로젝트에서만 사용하세요.')
        c,s=store._context(project_id,context_id,context_sha256)
        return example(p,c,s)

    @app.post('/api/projects/{project_id}/integration/preview')
    def preview_integration(project_id:str,data:IntegrationInput):return store.preview_integration(project_id,data)

    @app.post('/api/projects/{project_id}/integration/from-parking-plan')
    def auto_integration(project_id:str,data:AutoIntegrationInput):
        from .integration_auto import preview
        return preview(store,project_id,data)

    @app.post('/api/projects/{project_id}/integration/versions',status_code=201)
    def save_integration(project_id:str,data:IntegrationInput):return store.save_integration(project_id,data)

    @app.get('/api/projects/{project_id}/integration/versions')
    def integrations(project_id:str):return store.integrations(project_id)

    @app.get('/api/projects/{project_id}/integration/versions/{version_id}')
    def integration(project_id:str,version_id:str):return store.integration(project_id,version_id)

    @app.post('/api/projects/{project_id}/integration/versions/{version_id}/reinspect')
    def reinspect_integration(project_id:str,version_id:str):return store.reinspect_integration(project_id,version_id)

    @app.get("/api/search")
    def search(q: str = Query(min_length=2, max_length=300), category: Literal["ROAD", "PARCEL"] = "ROAD", page: int = Query(default=1, ge=1, le=10000)):
        return source.search(q.strip(), category, page)

    @app.get("/api/parcels/viewport")
    def parcel_viewport(west: float, south: float, east: float, north: float,
                        page: int = Query(default=1, ge=1, le=6)):
        return source.parcels_viewport(west,south,east,north,page)

    @app.get("/api/parcels")
    def parcels(lon: float = Query(ge=-180, le=180), lat: float = Query(ge=-85, le=85), page: int = Query(default=1, ge=1, le=10000)):
        return source.parcels(lon, lat, page)

    @app.get("/api/map/tiles/{z}/{x}/{y}.png")
    def tiles(z: int, x: int, y: int):
        if not (6 <= z <= 19 and 0 <= x < 2**z and 0 <= y < 2**z):
            return JSONResponse({"code": "INVALID_TILE"}, status_code=422)
        return Response(source.tile(z, x, y), media_type="image/png")

    @app.get("/")
    def home():
        return FileResponse(ROOT / "app/static/index.html")

    @app.get('/file-entry.js')
    def file_entry():return FileResponse(ROOT/'app/static/file-entry.js',media_type='application/javascript')

    app.mount("/static", StaticFiles(directory=ROOT / "app/static"), name="static")
    leaflet = ROOT / "node_modules/leaflet/dist"
    if leaflet.is_dir():
        app.mount("/leaflet", StaticFiles(directory=leaflet), name="leaflet")
    return app
