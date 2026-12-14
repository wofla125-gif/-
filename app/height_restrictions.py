"""Transient height-review routes. Designation discovery is not applicability.

Never turn a sheet's altitude range, consultation trigger, missing designation,
or an unsuccessful search into a building-height limit or an absence finding.
The catalog is a screening scope, not an exhaustive certificate of all laws.
"""
import re
from urllib.parse import quote

VERSION = 'height-restriction-routes-3'
MILITARY = '군사기지 및 군사시설 보호법'
PLANNING = '국토의 계획 및 이용에 관한 법률 시행령'

# id, label, designation clue, law/article anchors, next evidence needed.
ROUTES = (
    ('PLAN', '지구단위·정비·사업계획', r'지구단위|정비구역|재정비촉진|공공주택|택지개발|도시개발|도시혁신|복합용도', (),
     '결정·변경 고시, 시행지침과 계획도의 해당 획지, 최고높이·최고층수 및 변경 이력'),
    ('ZONE', '용도지역·건축물 용도별 층수', r'주거지역|상업지역|공업지역|녹지지역|관리지역|농림지역|자연환경보전지역', ((PLANNING, '제71조'),),
     '용도지역별 시행령 별표와 관할 조례의 건축물 용도·층수 제한 및 특례'),
    ('HEIGHT_DISTRICT', '고도지구', r'고도지구', ((PLANNING, '제74조'),),
     '고도지구 결정도·결정조서와 해당 지점의 높이 기준·완화 조건'),
    ('LANDSCAPE', '경관지구·경관관리', r'경관지구|경관관리|경관계획', ((PLANNING, '제72조'),),
     '경관지구 조례 또는 경관관리계획·심의 기준: 권장사항·심의 대상과 법정 상한 구분'),
    ('STREET_BLOCK', '가로구역별 높이 지정', r'가로구역|최고높이제한지역', (('건축법', '제60조'),),
     '허가권자의 가로구역 높이 지정 공고·도면 및 대지 포함 여부'),
    ('AIR_DEFENSE', '대공방어협조구역', r'대공방어협조', ((MILITARY, '제13조'), (MILITARY+' 시행령', '제13조')),
     '대공화기 수평조준선·지점별 기준고, 지반 표고와 관할부대 협의/위탁 조건. 갑지의 높이 범위는 건물 최고높이로 환산하지 않음'),
    ('MILITARY_FLIGHT', '군 비행안전구역', r'비행안전구역', ((MILITARY, '제10조'),),
     '비행안전구역의 구분·제한표면·기준 표고와 지형·예외 및 관할부대 확인'),
    ('MILITARY_PROTECTION', '군사시설 보호구역', r'군사.*보호구역|통제보호구역|제한보호구역', ((MILITARY, '제13조'),),
     '보호구역 범위, 허가·협의 대상 및 관할기관의 건축 조건'),
    ('AIRPORT', '공항·비행장 장애물 제한표면', r'장애물제한표면|장애물 제한표면|공항|비행장', (('공항시설법', '제34조'),),
     '공항/비행장 고시의 장애물 제한표면과 해당 지점 표고, 예외·항공학적 검토 여부'),
    ('HERITAGE', '문화·자연유산 주변 허용기준', r'문화유산|문화재|자연유산|역사문화환경|천연기념물|명승|고도보존|고도 보존',
     (('문화유산의 보존 및 활용에 관한 법률', '제13조'), ('자연유산의 보존 및 활용에 관한 법률', '제10조')),
     '유산별 건축행위 허용기준 고시·구역도, 지붕·최고점 기준 및 영향진단/허가 조건'),
    ('RADIO', '무선방위측정장치 보호', r'무선방위|전파.*보호', (('전파법', '제52조'),),
     '측정장치 보호 범위와 건축물·공작물 승인 대상. 절차 기준과 절대높이 제한 구분'),
    ('OTHER', '그 밖의 지역·사업별 높이 조건', r'개발제한|자연공원|공원구역|산지|도시계획시설|시설보호|보전지구|취락지구|특정용도|특구|경제자유|수변|상수원', (),
     '그 밖의 갑지 지정과 관할 인허가 조건의 높이·층수 규정. 이 목록만으로 모든 개별법 검토 완료로 보지 않음'),
)


def _matched(sheet, pattern):
    return [dict(z) for z in sheet.get('designations', [])
            if re.search(pattern, str(z.get('name', '')))]


def height_article_jobs(sheet):
    """Only relevant additional framework queries; no arbitrary local article numbers."""
    jobs = []
    for rid, _, pattern, anchors, _ in ROUTES:
        if rid == 'STREET_BLOCK' or _matched(sheet, pattern):
            jobs.extend(('LAW', title, article) for title, article in anchors)
    return list(dict.fromkeys(jobs))


def _reference(title, article):
    return {'title': title, 'clause': article,
            'reference': 'https://www.law.go.kr/법령/'+quote(title.replace(' ', ''))+'/'+quote(article),
            'role': 'FRAMEWORK_REFERENCE_NOT_PARCEL_DECISION'}


def _current(source, when):
    # Share the resolver's acquisition-date / historical-interval contract.
    from .legal_resolution import _temporal_reasons
    return not _temporal_reasons(source, when)


def _height_document_evidence(sheet, trace):
    from .height_research import official_url

    links, matches = {}, {}
    pnu = sheet.get('pnu')

    def add_link(source, page=None):
        reference = official_url(source.get('reference'))
        if reference:
            links.setdefault(reference, {k:source[k] for k in ('title', 'notice_number', 'issued_on') if source.get(k)})
            links[reference].update(reference=reference, page=links[reference].get('page') or page)
        return reference

    for row in trace.get('numeric_candidates', []):
        if row.get('kind') not in ('height_m', 'max_floors'):
            continue
        reference = add_link(row.get('source') or {}, row.get('page'))
        binding = row.get('parcel_binding') or {}
        exact = pnu and (row.get('address_row_pnu') == pnu or
                 (binding.get('status') == 'EXACT_ADDRESS_ROW_MATCH' and binding.get('pnu') == pnu
                  and binding.get('location') == sheet.get('location') and binding.get('verified_by')))
        if reference and exact:
            key = (reference, row.get('page'), row.get('plan_block'), row['kind'], row.get('value'))
            matches.setdefault(key, row)
    for source in trace.get('sources', []):
        if source.get('plan_trace', {}).get('direct_cap_mention'):
            add_link(source)
    return list(links.values()), list(matches.values())


def build_height_review(sheet, originals, trace, *, reference_date, collection_errors=(), research=None):
    """Compile verified sheet clues + fetched articles; no approval or DB writes.

    No absence certification adapter exists yet. Consequently none of these
    screening rows can emit VERIFIED_ABSENT merely from a blank designation.
    This explicit limitation is returned, instead of an unreachable 'none' UI.
    """
    from .legal_resolution import _sections
    complete = (sheet.get('identity_status') == 'PNU_AND_VISIBLE_LOT_MATCHED'
                and sheet.get('status') == 'SHEET_COLLECTED' and not sheet.get('incomplete_groups'))
    routes = []
    for rid, label, pattern, anchors, needed in ROUTES:
        matches = _matched(sheet, pattern)
        refs = [_reference(t, a) for t, a in anchors]
        linked = []
        for s in originals:
            if (s.get('title'), s.get('article')) in anchors and list(_sections(s)):
                linked.append({k:s[k] for k in ('provider', 'record_id', 'title', 'article', 'reference', 'effective_on') if k in s})
                linked[-1]['reference_date_verified'] = _current(s, reference_date)
                linked[-1]['body_completeness'] = s.get('body_completeness', 'NOT_CERTIFIED_COMPLETE')
        errors = [dict(e) for e in collection_errors if e.get('title') in {t for t, _ in anchors}]
        status = 'DESIGNATION_FOUND_REVIEW_REQUIRED' if matches else 'NOT_LISTED_ON_SHEET'
        if not complete:
            status = 'SHEET_INCOMPLETE'
        elif rid in ('STREET_BLOCK', 'OTHER'):
            status = 'REVIEW_REQUIRED'
        elif rid in ('AIR_DEFENSE', 'MILITARY_PROTECTION', 'RADIO') and matches:
            status = 'CONSULTATION_SCOPE_REVIEW_REQUIRED'
        if errors:
            # Keep the observed designation even when original retrieval failed.
            status = 'SOURCE_FETCH_INCOMPLETE'
        row = {'id':rid, 'label':label, 'status':status, 'designations':matches,
               'framework_references':refs, 'collected_sources':linked, 'collection_errors':errors,
               'next_evidence':needed, 'absence_verified':False,
               'calculation_enabled':False, 'height_limit_m':None, 'altitude_limit_m':None}
        if rid == 'PLAN':
            row['plan_source_count'] = len(trace.get('sources', []))
            row['plan_blockers'] = list(trace.get('blockers', []))
            row['candidates'] = [{k:c.get(k) for k in ('kind', 'value', 'unit', 'scope', 'page', 'source', 'plan_block')}
                                 for c in trace.get('numeric_candidates', []) if c.get('kind') in ('height_m', 'max_floors')]
            if row['candidates']:
                row['status'] = 'SOURCE_CONDITION_FOUND_SCOPE_UNVERIFIED'
            if trace.get('status') in ('FETCH_FAILED', 'COLLECTOR_UNAVAILABLE'):
                row['status'] = 'SOURCE_FETCH_INCOMPLETE'
        routes.append(row)
    consultations = [r for r in routes if r['id'] in ('AIR_DEFENSE', 'MILITARY_PROTECTION', 'RADIO') and r['designations']]
    if consultations:
        summary = '협의·승인 대상 구역 기재 · 해당 지점의 조건 확인 필요'
    elif any(r.get('candidates') for r in routes):
        summary = '계획 높이·층수 기재 확인 · 획지와 다른 높이 규제 대조 필요'
    unclassified = [dict(z) for z in sheet.get('designations', [])
                    if not any(re.search(r[2], str(z.get('name', ''))) for r in ROUTES)]
    coverage = trace.get('collection_coverage') or {}
    sources = trace.get('sources', [])
    review_blockers = set(trace.get('blockers', [])) - {
        'EXACT_PARCEL_PLAN_NOT_IDENTIFIED',
        'AMENDMENT_EFFECTIVE_DATES_AND_SPATIAL_SCOPE_UNVERIFIED',
        'PLAN_AND_ORDINANCE_EXCEPTION_REVIEW_REQUIRED',
    }
    has_other_scope = any(r['designations'] for r in routes if r['id'] not in ('ZONE', 'PLAN'))
    plan_linked = not routes[0]['designations'] or any(
        s.get('plan_trace', {}).get('association') in ('EXACT_LOT_BODY', 'CURRENT_SHEET_PLAN_NAME', 'LINKED_PLAN_NAME')
        for s in sources)
    unresolved_area = any(s.get('plan_trace', {}).get('association') == 'HEIGHT_AREA_SCOPE_UNRESOLVED'
                          for s in sources)
    has_leads = (any(r.get('candidates') for r in routes)
                 or any(row.get('plan_trace', {}).get('direct_cap_mention') for row in sources)
                 or bool((research or {}).get('leads')))
    no_cap_found = (complete and bool(reference_date) and coverage.get('height_notice_search_complete')
                    and not review_blockers and not trace.get('errors') and not has_leads
                    and plan_linked and not unresolved_area and not has_other_scope and not unclassified)
    documents, parcel_matches = _height_document_evidence(sheet, trace)
    if parcel_matches:
        search_status = 'PARCEL_CAP_FOUND'
        summary = '고시·지침에서 선택 필지의 높이·층수 기재 확인'
    elif documents:
        search_status = 'CAP_DOCUMENT_PARCEL_UNMATCHED'
        summary = '높이·층수 기준이 있는 고시·지침 확보 · 선택 필지의 적용 항목 미확인'
    else:
        search_status = ('POTENTIAL_CAP_FOUND' if has_leads else
                         'NO_CAP_FOUND_IN_REVIEWED_NOTICES' if no_cap_found else 'INCOMPLETE')
    if not documents and not consultations and not any(r.get('candidates') for r in routes):
        if has_leads:
            summary = '고시·지침의 높이 또는 층수 관련 근거 확보 · 해당 필지 적용 조건 확인'
        elif no_cap_found:
            summary = '조회한 고시에서 별도 최고높이·최고층수 없음 · 거리 기준 검토'
        else:
            summary = '별도 최고높이·최고층수 추가 확인 필요 · 거리 기준 예비 검토'
    return {'format':'HEIGHT_RESTRICTION_REVIEW_1', 'version':VERSION,
            'pnu':sheet.get('pnu'), 'reference_date':reference_date, 'sheet_reference':sheet.get('reference'),
            'status':'REVIEW_REQUIRED', 'summary':summary, 'routes':routes,
            'unclassified_designations':unclassified,
            'fixed_maximum_status':'UNRESOLVED', 'height_limit_m':None,
            'direct_cap_search_status': search_status,
            'direct_cap_review_sources': documents if search_status == 'CAP_DOCUMENT_PARCEL_UNMATCHED' else [],
            'direct_cap_parcel_matches': [
                {k: row.get(k) for k in ('kind', 'value', 'unit', 'plan_block', 'page', 'source')}
                for row in parcel_matches],
            'absence_verified':False, 'calculation_enabled':False, 'persistable':False,
            'retention':'TRANSIENT_ONLY',
            'absence_requirement':'관련 경로의 기준일·필지 전체 범위·원문/변경 이력을 확인해 모두 비대상 또는 별도 상한 없음으로 판정해야 별도 최고높이 제한 없음을 표시합니다.',
            'automation_limit':'구역별 원문·도면과 해당 지점의 적용성을 모두 확인하는 자동 판정은 아직 완성되지 않았습니다. 갑지 미기재·검색 0건·통신 실패로 제한 없음을 판정하지 않습니다.',
            'relative_height_constraints':['DAYLIGHT_BOUNDARY', 'NORTH_SUNLIGHT', 'BUILDING_SEPARATION'],
            'relative_height_note':'별도 최고높이 제한이 없더라도 정북일조·채광·인동거리 및 용도별 층수 조건은 별도로 적용합니다.'}
