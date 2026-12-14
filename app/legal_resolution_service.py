"""Read-only, revision-bound official-law resolution for the selected site."""
from datetime import date, datetime, timedelta, timezone
from pydantic import Field
from .models import StrictInput
from .geometry import GeometryError, canonical_hash

VERSION = 'site-legal-resolution-2'
PROGRESS_VERSION = 'site-legal-progress-1'


def today_kst():
    return datetime.now(timezone(timedelta(hours=9))).date()


class ResolutionRequest(StrictInput):
    expected_revision: int = Field(ge=1, strict=True)
    reference_date: date | None = None


def plan_height_scenarios(parcel):
    """Only combine height and storeys from a single identified facility-plan row."""
    from .height_budget import scenarios
    groups = {}
    for row in (parcel.get('plan_trace') or {}).get('numeric_candidates', []):
        if row.get('scope') != 'ARCHITECTURAL_FACILITY_PLAN' or not row.get('document_sha256') or not row.get('clause'):
            continue
        key = (row['document_sha256'], row['page'], row['clause'])
        groups.setdefault(key, []).append(row)
    budgets = []
    for (_, page, _), rows in groups.items():
        heights = {r['value'] for r in rows if r['tier'] == 'FACILITY_HEIGHT'}
        floors = {r['value'] for r in rows if r['tier'] == 'FACILITY_STOREYS'}
        if len(heights) != 1 or len(floors) != 1:
            continue
        height, limit = heights.pop(), floors.pop()
        if height <= 0 or limit < 1 or int(limit) != limit:
            continue
        budget = scenarios(height, int(limit))
        budgets.append({'notice': rows[0]['source'].get('notice_number'), 'page': page,
                        'reference': rows[0]['source'].get('reference'), 'budget': budget})
    return budgets


def resolve(store, collector, project_id, request, *, progress=None, cancelled=None):
    import os
    from .desktop_accounts import enabled, research_context
    if (enabled() and os.environ.get('SITE_HEIGHT_PROVIDER') == 'chatgpt'
            and store.get(project_id).get('data_class') == 'REAL'):
        with research_context() as context:
            result = _resolve(store, collector, project_id, request, progress=progress, cancelled=cancelled)
            result['desktop_research_context'] = context
            result['sha256'] = canonical_hash({k:v for k,v in result.items() if k!='sha256'})
            return result
    return _resolve(store, collector, project_id, request, progress=progress, cancelled=cancelled)


def _resolve(store, collector, project_id, request, *, progress=None, cancelled=None):
    from .legal_resolution import resolve_site_legal_conditions
    project = store.get(project_id)
    if project['revision'] != request.expected_revision:
        raise GeometryError('REVISION', '대지 입력이 변경됐습니다. 현재 선택으로 다시 조회하세요.', 409)
    context = project['regulations']['context']
    when = request.reference_date or today_kst()
    origin = 'REQUESTED' if request.reference_date else 'TODAY_DEFAULT'
    def report(event):
        if cancelled and cancelled():
            raise ResolutionCancelled()
        if store.get(project_id)['revision'] != project['revision']:
            raise GeometryError('REVISION', '조회 중 대지 조건이 바뀌어 이전 결과를 적용하지 않았습니다.', 409)
        if progress:
            progress(event)
    report({'percent':0,'stage':'START','label':'선택 필지 법규 조회 준비'})
    result = resolve_site_legal_conditions(collector, project['site']['selected_parcel_ids'],
        reference_date=when.isoformat(), planned_use=context.get('planned_use'),
        research_height=project.get('data_class') == 'REAL',
        **({'progress':report} if progress or cancelled else {}))
    current = store.get(project_id)
    if current['revision'] != project['revision']:
        raise GeometryError('REVISION', '조회 중 대지 조건이 바뀌어 이전 결과를 적용하지 않았습니다.', 409)
    report({'percent':98,'stage':'FINALIZE','label':'필지별 결과와 기준일 대조'})
    result.update(project_id=project_id, input_revision=project['revision'],
                  reference_date_origin=origin, service_version=VERSION,
                  search_address=project['input_address'])
    from .source_scenarios import compile_scenarios
    result['source_scenarios'] = compile_scenarios(project, result)
    from .source_profile_comparison import attach_comparisons
    attach_comparisons(project,result['source_scenarios'],store)
    if project.get('data_class') == 'REAL':
        from .site_plan_height_reference import document_example
        for failure in result.get('failures', []):
            example = document_example(failure, when, context.get('planned_use'))
            if example:
                if 'values' in example:
                    attach_comparisons(project, {'scenarios':[example]}, store)
                failure['publication_example'] = example
    for parcel in result['parcels']:
        parcel['plan_height_scenarios'] = [
            {'notice':case['source']['notice_number'], 'page':case['source']['page'],
             'reference':case['source']['reference'], 'budget':case['calculation']}
            for case in result['source_scenarios']['scenarios'] if case['pnu']==parcel['pnu']
        ]
    if store.get(project_id)['revision'] != project['revision']:
        raise GeometryError('REVISION', '조회 중 대지가 변경되어 이전 조건부 계산을 취소했습니다.', 409)
    result['sha256'] = canonical_hash({k:v for k,v in result.items() if k!='sha256'})
    return result


class ResolutionCancelled(Exception):
    """The transient request no longer has a consumer."""
