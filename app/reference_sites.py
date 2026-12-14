"""Published reference conditions, separate from verified engine inputs.

Only bundled, source-attributed cases can be installed. No web content is executed,
and no plan figure is promoted to a verified parcel, legal rule or design result.
"""
import json
from pathlib import Path
from .geometry import canonical_hash, GeometryError
from .models import ProjectCreate

CASES = {'wangsuk-a2': Path(__file__).parent / 'static/reference-sites/wangsuk-a2.json'}


def load_case(key):
    if key not in CASES:
        raise KeyError(key)
    case = json.loads(CASES[key].read_text(encoding='utf-8'))
    if case.get('format') != 'PUBLISHED_SITE_REFERENCE_V1' or case.get('id') != key:
        raise GeometryError('REFERENCE_INVALID', '공개 조건 자료의 형식을 확인하세요.')
    if case.get('use_in_calculation') is not False or case.get('boundary_geometry') is not None:
        raise GeometryError('REFERENCE_INVALID', '공개 참고 조건을 검증된 계산 입력으로 사용할 수 없습니다.')
    sources = {s['id'] for s in case['sources'] if s.get('url') and s.get('locator')}
    for claim in case['claims']:
        if (not set(claim['source_ids']) <= sources or claim.get('use_in_calculation') is not False
                or (claim.get('value') is not None and not claim['source_ids'])):
            raise GeometryError('REFERENCE_INVALID', '조건의 출처 또는 적용 상태를 확인하세요.')
    from .project_archive import privacy
    privacy(case, 'REAL')
    return case


def install(store, key):
    case = load_case(key)
    digest = canonical_hash(case)
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        for row in db.execute('SELECT body FROM projects ORDER BY rowid DESC'):
            old = json.loads(row[0])
            reference = old.get('reference_conditions', {})
            if (reference.get('sha256') == digest and reference.get('case') == case
                    and old.get('input_address') == case['input_address'] and old.get('data_class') == 'REAL'):
                return {'created': False, 'project': store.upgrade(old)}
        project = store.new_project(ProjectCreate(name=case['project_name'], input_address=case['input_address']))
        project['reference_conditions'] = {'sha256': digest, 'case': case,
            'status': 'PUBLISHED_REFERENCE_ONLY', 'use_in_calculation': False}
        project['site']['unknown_reasons'].update(
            project_boundary='A-2 블록 식별 완료. 공식 좌표·경계 정합과 보관 가능 공간자료 검수 필요',
            site_area_m2='공식 문서 면적은 참고 조건에 보관. 산정 대지면적·공제·경계 대조 전')
        db.execute('INSERT INTO projects VALUES (?, ?, ?)',
                   (project['id'], project['revision'], json.dumps(project, ensure_ascii=False, allow_nan=False)))
    return {'created': True, 'project': project}
