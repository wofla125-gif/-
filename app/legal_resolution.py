"""Read-only, parcel-bound compilation of official legal source conditions.

This module resolves *what a fetched clause says*, its exact zone row and its
remaining applicability questions.  It never manufactures an OWNER_REVIEWED
record.  A verified base condition is useful for conditional review, but is not
the complete site RuleSet (district plans, exceptions and geometry still matter).
Provider text, extracted values and policies in this response are transient.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .evidence_hierarchy import district_status
from .parcel_laws import collect_materials, pnu_params, zone_name, sheet_url
from .vworld import ProviderError

VERSION = 'parcel-source-resolution-1'
KINDS = ('COVERAGE', 'FAR', 'BOUNDARY_SETBACK', 'HEIGHT', 'DAYLIGHT_BOUNDARY',
         'NORTH_SUNLIGHT', 'BUILDING_SEPARATION')
LABELS = dict(zip(KINDS, ('건폐율', '용적률', '대지 안의 공지·건축선', '최고높이',
                          '채광창 대지경계 이격', '정북 일조 이격', '인동거리')))
TOPICS = {'COVERAGE': ('건폐율',), 'FAR': ('용적률',),
          'BOUNDARY_SETBACK': ('대지 안의 공지', '건축선'),
          'HEIGHT': ('높이 제한', '높이제한', '최고높이', '최고 높이', '고도지구'),
          'DAYLIGHT_BOUNDARY': ('채광',), 'NORTH_SUNLIGHT': ('정북',),
          'BUILDING_SEPARATION': ('마주보', '마주 보', '인동')}
ZONE = re.compile(r'제[123]종(?:전용|일반)주거지역|준주거지역|(?:중심|일반|근린|유통)상업지역|'
                  r'(?:전용|일반|준)공업지역|(?:보전|생산|자연)녹지지역|'
                  r'(?:보전|생산|계획)관리지역|농림지역|자연환경보전지역')
ARTICLE = re.compile(r'제\s*(\d{1,4})\s*조(?:\s*의\s*(\d{1,3}))?')
PARTIAL = re.compile(r'저촉|일부|부분|걸[치쳐]|경계|미지정|예정|미수립|해제')
EXCEPTION = re.compile(r'다만|불구하고|특례|완화|가산|심의|경과조치|적용례|제외|한정|따로\s*정')
OFFICIAL_PROVIDERS = {'EUM_ZONE', 'EUM', 'LAW', 'ORDIN'}
MAX_ARTICLE_REQUESTS = 18


class LegalCandidate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    kind: str
    value: float | None = None
    unit: str = 'policy'
    policy: dict | None = None
    zone: str | None = None
    source: dict
    clause: str
    excerpt: str
    status: str = 'SOURCE_DERIVED_CANDIDATE'
    source_condition_enabled: bool = False
    calculation_enabled: bool = False
    legal_status: Literal['UNKNOWN'] = 'UNKNOWN'
    unresolved_reasons: list[str] = Field(default_factory=list)


class LegalField(BaseModel):
    model_config = ConfigDict(extra='forbid')
    kind: str
    label: str
    status: str
    value: float | None = None
    derived_value: float | None = None
    unit: str
    policy: dict | None = None
    candidates: list[LegalCandidate] = Field(default_factory=list)
    source_links: list[dict] = Field(default_factory=list)
    unresolved_reasons: list[str] = Field(default_factory=list)
    next_actions: list[str] = Field(default_factory=list)
    source_condition_enabled: bool = False
    calculation_enabled: bool = False
    legal_status: Literal['UNKNOWN'] = 'UNKNOWN'


def _flat(value):
    return re.sub(r'\s+', '', value or '').replace('ㆍ', '·')


def _article(value):
    m = ARTICLE.search(value or '')
    return '제'+m[1]+'조'+('의'+m[2] if m[2] else '') if m else None


def _iso(value):
    try:
        return date.fromisoformat(str(value)) if value else None
    except (TypeError, ValueError):
        return None


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':')).encode()).hexdigest()


def _unique(values):
    return list(dict.fromkeys(values))


def _sources(materials):
    """Accept the existing regulations/notices responses without modifying them."""
    if materials is None:
        return []
    packs = list(materials.values()) if isinstance(materials, dict) and 'groups' not in materials else [materials]
    if isinstance(materials, list):
        packs = materials
    result = {}
    for pack in packs:
        if not isinstance(pack, dict):
            continue
        for group in pack.get('groups', []):
            for source in group.get('sources', []):
                if source.get('provider') not in OFFICIAL_PROVIDERS:
                    continue
                key = (source['provider'], source.get('record_id'))
                if key not in result:
                    result[key] = copy.deepcopy(source)
                else:
                    result[key].setdefault('parcel_evidence', []).extend(copy.deepcopy(source.get('parcel_evidence', [])))
    return list(result.values())


def _source_ref(source, clause=None):
    keys = ('provider', 'record_id', 'title', 'reference', 'issued_on', 'effective_on', 'acquired_on',
            'collection_transport', 'upstream_version', 'collection_status', 'body_completeness')
    result = {k: source.get(k) for k in keys if source.get(k) is not None}
    if clause:
        result['clause'] = clause
    result['retention'] = 'TRANSIENT_ONLY'
    return result


def _linked(source, pnu):
    return any(e.get('pnu') == pnu and e.get('method') in
               ('DIRECT_DESIGNATION_LINK', 'MCP_MATCHED_EUM_LAW_TITLE', 'SERVER_MATCHED_EUM_ARTICLE')
               for e in source.get('parcel_evidence', []))


def _sections(source):
    """Keep official paragraph attribution; a title/citation alone is not a body."""
    if source.get('provider') == 'EUM_ZONE':
        for part in source.get('law_sections', []):
            if part.get('view_text'):
                yield dict(part, source=source, original=False)
        return
    body = source.get('body') or source.get('view_text') or ''
    if not body or source.get('body_completeness') == 'MCP_OVERVIEW_OR_TOC_ONLY':
        return
    article = source.get('article')
    headings = list(re.finditer(r'(?m)^[ \t]*(제\s*\d{1,4}\s*조(?:\s*의\s*\d{1,3})?)[ \t]*(?:\([^()\r\n]{1,160}\)|[^\n]*\n)', body))
    for i, head in enumerate(headings):
        if article and _article(head[1]) != article:
            continue
        text = body[head.start():headings[i+1].start() if i+1 < len(headings) else len(body)].strip()
        if len(text[head.end()-head.start():].strip()) < 8:
            continue
        yield {'law_title': source.get('title', ''), 'article_title': head[0].strip(),
               'view_text': text, 'truncated': False, 'source': source, 'original': True}


def _municipality_matches(title, sheet):
    """The sheet's visible location, not the project's search address, is authority."""
    name = re.split(r'\s+(?:도시계획|건축|주차장|주택)', title, maxsplit=1)[0].strip()
    location = sheet.get('location', '')
    # Eum attributes metropolitan ordinances to districts and provincial/city
    # ordinances to their constituent parcels; do not compare 5 digits literally.
    return bool(name and location and (location.startswith(name+' ') or name in location.split()))


def _temporal_reasons(source, reference_date):
    when = _iso(reference_date)
    if when is None:
        return ['REFERENCE_DATE_REQUIRED']
    effective = _iso(source.get('effective_on'))
    if effective is None:
        return ['SOURCE_EFFECTIVE_DATE_MISSING']
    if effective > when:
        return ['SOURCE_NOT_YET_EFFECTIVE']
    # A current text fetched now cannot prove an arbitrary historical date.
    verified_from = _iso(source.get('verified_effective_from'))
    verified_to = _iso(source.get('verified_effective_to'))
    if source.get('history_status') == 'VERIFIED_INTERVAL' and verified_from and verified_to:
        return [] if verified_from <= when <= verified_to else ['REFERENCE_DATE_OUTSIDE_VERIFIED_INTERVAL']
    if source.get('_exact_current_search') and _iso(source.get('acquired_on')) == when:
        return []
    return ['SOURCE_HISTORY_FOR_REFERENCE_DATE_UNVERIFIED']


def _zone_rows(sheet):
    result = []
    for z in sheet.get('designations', []):
        if z.get('group') != 'NATIONAL_PLANNING_ACT':
            continue
        match = ZONE.fullmatch(_flat(zone_name(z.get('name', ''))))
        if match:
            result.append({'name': match[0], 'code': z.get('code'),
                           'partial': bool(PARTIAL.search(z.get('name', ''))),
                           'designation': z.get('name'), 'region': z.get('region')})
    return list({(z['name'], z['code']): z for z in result}.values())


def _base_reasons(section, sheet, when, planned_use, zones):
    src = section['source']; reasons = []
    if not _linked(src, sheet['pnu']):
        reasons.append('PARCEL_SOURCE_LINK_UNVERIFIED')
    if src.get('provider') not in ('LAW', 'ORDIN') or not section['original']:
        reasons.append('OFFICIAL_ORIGINAL_ARTICLE_REQUIRED')
    if src.get('provider') == 'ORDIN' and not _municipality_matches(section['law_title'], sheet):
        reasons.append('ORDINANCE_JURISDICTION_MISMATCH')
    if section.get('truncated'):
        reasons.append('ARTICLE_TRUNCATED')
    reasons.extend(_temporal_reasons(src, when))
    if not planned_use:
        reasons.append('PLANNED_USE_REQUIRED')
    if len(zones) != 1:
        reasons.append('MULTIPLE_OR_MISSING_ZONES_REQUIRE_SPATIAL_ALLOCATION')
    elif zones[0]['partial']:
        reasons.append('PARTIAL_ZONE_REQUIRES_SPATIAL_ALLOCATION')
    if any(z.get('region') != sheet['pnu'][:5] for z in zones):
        reasons.append('ZONE_JURISDICTION_MISMATCH')
    if sheet.get('status') != 'SHEET_COLLECTED' or sheet.get('incomplete_groups'):
        reasons.append('PARCEL_SHEET_INCOMPLETE')
    return reasons


def parse_percentage_conditions(section, sheet, reference_date=None, planned_use=None):
    """Compile exact base rows only. Never choose the lowest of competing rows.

    Schools, relaxations, ranges and conditional rows are not the general base.
    Full exceptions are preserved as blockers; Eum's excerpt is still useful as
    a documented candidate while the official original is unavailable.
    """
    text = section['view_text']; flat = _flat(text); heading = _flat(section.get('article_title', ''))
    zones = _zone_rows(sheet); output = []
    if re.search(r'완화|특례|학교|그밖|그외|기타|증가', heading):
        return output
    for kind, word in [('COVERAGE', '건폐율'), ('FAR', '용적률')]:
        if word not in heading or not re.search(r'용도지역(?:안|에서|별)', heading):
            continue
        if not re.search(r'다음각호|용도지역별', flat):
            continue
        for zone in zones:
            pattern = re.compile(re.escape(zone['name'])+r'[:：]([0-9]+(?:\.[0-9]+)?)(?:퍼센트|%)')
            matches = list(pattern.finditer(flat))
            for match in matches:
                value = float(match[1]); reasons = _base_reasons(section, sheet, reference_date, planned_use, zones)
                tail = flat[match.end():match.end()+35]
                if len(matches) != 1:
                    reasons.append('CONFLICTING_ZONE_ROWS')
                is_range = bool(re.match(r'이상|부터|내지|[~～∼]|\([^)]*\d', tail))
                if is_range:
                    reasons.append('RANGE_OR_QUALIFIED_ROW_NOT_SCALAR')
                if not 0 <= value <= (100 if kind == 'COVERAGE' else 10000):
                    reasons.append('VALUE_OUT_OF_SUPPORTED_RANGE')
                if EXCEPTION.search(text):
                    reasons.append('CLAUSE_EXCEPTIONS_REQUIRE_FACTS')
                if section['source'].get('provider') == 'LAW':
                    reasons.append('NATIONAL_ENVELOPE_REQUIRES_LOCAL_ORDINANCE')
                reasons = _unique(reasons)
                clause = (_article(section.get('article_title')) or section.get('article_title', '조문 확인 필요'))
                # Preserve the numbered item when the original supplies it.
                item = re.search(r'(\d+)\.'+re.escape(zone['name'])+r'[:：]', flat[:match.end()])
                if item:
                    clause += ' 제'+item[1]+'호'
                output.append(LegalCandidate(kind=kind, value=None if is_range else value, unit='percent', zone=zone['name'],
                    source=_source_ref(section['source'], clause), clause=clause,
                    excerpt=text[:1800], unresolved_reasons=reasons,
                    status='VERIFIED_BASE_CANDIDATE' if not reasons else 'SOURCE_DERIVED_CANDIDATE',
                    source_condition_enabled=not reasons).model_dump())
    return output


def _ratio(text):
    match = re.search(r'높이(?:의)?(?:각)?([0-9]+(?:\.[0-9]+)?)배', text)
    if match:
        return float(match[1])
    match = re.search(r'높이(?:의)?([0-9]+)분의([0-9]+)', text)
    return float(match[2])/float(match[1]) if match and int(match[1]) else None


def parse_distance_conditions(section, sheet, reference_date=None, planned_use=None):
    """Extract typed base formulas, retaining statutory exceptions and site needs."""
    text = section['view_text']; flat = _flat(text); src = section['source']
    title = _flat(section.get('law_title')); article = _article(section.get('article_title'))
    output = []
    # Only actual building ordinance/decree provisions carry these formulas.
    if not (title.endswith('건축조례') or title == '건축법시행령'):
        return output
    common = _base_reasons(section, sheet, reference_date, planned_use, _zone_rows(sheet))
    if EXCEPTION.search(text):
        common.append('CLAUSE_EXCEPTIONS_REQUIRE_FACTS')
    common.extend(['BOUNDARY_CLASSIFICATION_REQUIRED', 'HEIGHT_DATUM_AND_PARTS_REQUIRED'])

    def add(kind, policy, locator, excerpt):
        output.append(LegalCandidate(kind=kind, policy=policy, source=_source_ref(src, locator),
            clause=locator, excerpt=excerpt[:1800], unit='policy',
            status='PARSED_CONDITIONAL_POLICY', unresolved_reasons=_unique(common)).model_dump())

    if '정북' in flat:
        first = re.split(r'②|제2항', flat, maxsplit=1)[0]
        low = re.search(r'높이([0-9]+(?:\.[0-9]+)?)미터이하(?:인|의)?부분[:：]?[^①②③④]{0,70}?([0-9]+(?:\.[0-9]+)?)미터이상', first)
        high = re.search(r'높이([0-9]+(?:\.[0-9]+)?)미터를?초과(?:하는|한)?부분[:：]?(.{0,100})', first)
        ratio = _ratio(high[2]) if high else None
        if low and high and float(low[1]) == float(high[1]) and ratio is not None:
            add('NORTH_SUNLIGHT', {'format':'NORTH_SUNLIGHT_BASE_1', 'direction':'TRUE_NORTH',
                'height_bands':[{'min_height_m':0.0,'max_height_m':float(low[1]),'min_distance_m':float(low[2]),'height_ratio':None},
                                {'min_height_m':float(high[1]),'max_height_m':None,'min_distance_m':None,'height_ratio':ratio}],
                'scope':'전용주거지역·일반주거지역의 기본 규정', 'exceptions_resolved':False},
                (article or '')+' 제1항', text)
    if title == '건축법시행령' and article == '제86조':
        daylight = re.search(r'직각방향으로[^。;]{0,100}?수평거리의([0-9]+(?:\.[0-9]+)?)배', flat)
        if daylight:
            ratio = float(daylight[1])
            if ratio > 0:
                add('DAYLIGHT_BOUNDARY', {'format':'DAYLIGHT_BOUNDARY_BASE_1','direction':'WINDOW_NORMAL',
                    'maximum_height_per_distance':ratio,'minimum_distance_per_height':1/ratio,
                    'scope':'공동주택 일반 본문 기준; 기숙사·다세대·준주거 예외 별도',
                    'exceptions_resolved':False}, article+' 제3항 제1호', text)
    # Seoul/local and national provisions have a distinguishable numbered
    # facing-window item. Capture its factor; do not conflate it with north H/2.
    match = re.search(r'채광을위한창문등이있는벽면으로부터직각방향으로건축물각부분(?:의)?높이(?:의)?([0-9]+(?:\.[0-9]+)?)배', flat)
    if match and ('마주보' in flat or '인동' in flat):
        add('BUILDING_SEPARATION', {'format':'FACING_DAYLIGHT_BASE_1','direction':'WINDOW_NORMAL',
            'height_ratio':float(match[1]),'scope':'마주보는 채광창 벽면의 기본 규정',
            'exceptions_resolved':False,'alternative_daylight_simulation_reviewed':False},
            (article or '')+' 채광창 벽면 기본항목', text)
    return output


def _core_articles(sections):
    """Eum DOM's exact law titles/articles, plus directly relevant national bases."""
    jobs = {}
    important = ('건폐율', '용적률', '대지안의공지', '일조', '높이제한', '최고높이')
    for part in sections:
        title = part['law_title'].strip(); heading = _flat(part.get('article_title'))
        article = _article(heading)
        if not article or not any(word in heading for word in important):
            continue
        provider = 'ORDIN' if title.endswith('조례') else 'LAW' if title.endswith(('법','시행령','시행규칙')) else None
        if provider:
            jobs[(provider,title,article)] = True
    # National scope anchors are exact titles/clauses, never guessed local
    # numbers. They are fetched as bodies and remain UNKNOWN until matched.
    for article in ('제60조','제61조'):
        jobs[('LAW','건축법',article)] = True
    for article in ('제86조','제119조'):
        jobs[('LAW','건축법 시행령',article)] = True
    def rank(job):
        provider, title, article = job
        linked = next((s for s in sections if s['law_title'] == title and _article(s['article_title']) == article), None)
        head = _flat(linked['article_title']) if linked else ''
        base = any(word in head for word in ('용도지역안','용도지역에서','대지안의공지','일조'))
        return (0 if provider == 'ORDIN' and base else 1 if title == '건축법 시행령' and article == '제86조' else 2,
                title, int(ARTICLE.search(article)[1]))
    return sorted(jobs, key=rank)


def _fetch_originals(collector, sheet, sections, checkpoint=None):
    from concurrent.futures import ThreadPoolExecutor
    from .height_restrictions import height_article_jobs
    jobs = _core_articles(sections)
    # Separate bounded allowance preserves existing base/spacing queries.
    height_jobs = [j for j in height_article_jobs(sheet) if j not in jobs[:MAX_ARTICLE_REQUESTS]]
    selected_jobs = jobs[:MAX_ARTICLE_REQUESTS] + height_jobs[:12]
    groups = {}
    for job in selected_jobs:
        groups.setdefault(job[:2], []).append(job)
    def run(group):
        return _fetch_title_articles(collector, sheet, sections, group, checkpoint=checkpoint)
    results, errors = [], []
    with ThreadPoolExecutor(max_workers=3) as pool:
        for records, problems in pool.map(run, groups.values()):
            results.extend(records)
            errors.extend(problems)
    if len(jobs) > MAX_ARTICLE_REQUESTS:
        errors.append({'code':'ARTICLE_COLLECTION_LIMIT','omitted_count':len(jobs)-MAX_ARTICLE_REQUESTS})
    for _, title, article in height_jobs[12:]:
        errors.append({'code':'HEIGHT_ARTICLE_COLLECTION_LIMIT','title':title,'article':article,
                       'message':'추가 높이 규제 조문 조회 한도에 도달했습니다.'})
    return results, errors


def _fetch_title_articles(collector, sheet, sections, jobs, checkpoint=None):
    result = []; errors = []; listings = {}; cache = {}
    for provider, title, article in jobs:
        if checkpoint:
            checkpoint(f'{title} {article} 원문 조회')
        key = provider, title
        try:
            if key not in listings:
                pages = []; exact_records = {}; page = 1
                while page <= 5:
                    listing = collector.search(provider,title,page)
                    pages.append(listing)
                    for item in listing.get('items',[]):
                        if _flat(item.get('title')) == _flat(title):
                            exact_records[item.get('record_id')] = item
                    if not listing.get('has_more'):
                        break
                    page += 1
                listings[key] = {'items':list(exact_records.values()),
                    'has_more':bool(pages[-1].get('has_more') or pages[-1].get('omitted_count')),
                    'pages_fetched':len(pages)}
            listing = listings[key]
            exact = [s for s in listing.get('items', []) if _flat(s.get('title')) == _flat(title)]
            if len(exact) != 1:
                raise ProviderError('LAW_TITLE_AMBIGUOUS','정확한 명칭의 단일 현행 원문을 특정하지 못했습니다.',502)
            selected = exact[0]
            if getattr(collector, 'mcp', None) is not None:
                detail = collector.mcp.detail(provider, selected['record_id'], article,
                                              reference_date=None)
            else:
                record = provider, selected['record_id']
                if record not in cache:
                    cache[record] = collector.detail(*record)
                detail = dict(cache[record], article=article)
            if _flat(detail.get('title')) != _flat(title):
                raise ProviderError('LAW_TITLE_MISMATCH','원문 명칭이 연결한 조문 명칭과 다릅니다.',502)
            for k in ('effective_on','issued_on'):
                if selected.get(k) and detail.get(k) and selected[k] != detail[k]:
                    raise ProviderError('LAW_RECORD_DATE_MISMATCH','목록과 조문 원문의 시행·공포일이 다릅니다.',502)
                detail[k] = detail.get(k) or selected.get(k)
            detail['_exact_current_search'] = not listing.get('has_more')
            if listing.get('has_more'):
                errors.append({'provider':provider,'title':title,'code':'EXACT_TITLE_SEARCH_LIMIT',
                               'pages_fetched':listing['pages_fetched']})
            detail['parcel_evidence'] = [{'pnu':sheet['pnu'],'method':'SERVER_MATCHED_EUM_ARTICLE'}] if any(
                _linked(s['source'],sheet['pnu']) and s['law_title'] == title and _article(s['article_title']) == article
                for s in sections) else []
            # Direct national framework anchors are collection leads, never a
            # fabricated parcel applicability claim.
            detail['collection_scope'] = 'EXACT_EUM_ARTICLE' if detail['parcel_evidence'] else 'NATIONAL_FRAMEWORK_ANCHOR'
            result.append(detail)
        except ProviderError as exc:
            errors.append({'provider':provider,'title':title,'article':article,'code':exc.code,'message':exc.message})
            if exc.code in {'LAW_MCP_VERSION','LAW_MCP_CONNECTION','LAW_MCP_RATE_LIMIT','LAW_TITLE_AMBIGUOUS','LAW_MCP_PROTOCOL'}:
                break
    if len(jobs) > MAX_ARTICLE_REQUESTS:
        errors.append({'code':'ARTICLE_COLLECTION_LIMIT','omitted_count':len(jobs)-MAX_ARTICLE_REQUESTS})
    return result, errors


NEXT = {
    'COVERAGE':['해당 획지의 계획 건폐율과 관할 조례 기본값·예외의 적용 관계 확인', '건축면적·대지면적 산정 정책 연결'],
    'FAR':['해당 획지의 기준·허용·상한 용적률 및 인센티브 자격 확인', '용적률 산입 연면적·대지면적 정책 연결'],
    'BOUNDARY_SETBACK':['관할 건축 조례가 인용한 별표의 용도·규모별 행과 건축선/인접경계 구분', '해당 획지 지침의 건축한계선·벽면선·도로 결정도 대조'],
    'HEIGHT':['해당 획지의 결정조서·계획도·지침에서 최고높이/층수 특정', '고도·군사·항공 제한의 표고 기준과 법정 높이 산입·기준면 대조'],
    'DAYLIGHT_BOUNDARY':['공동주택 세부 용도·창·경계별 적용/예외 분류', '높이 기준고·채광창 직각방향의 실제 경계 형상 연결'],
    'NORTH_SUNLIGHT':['용도지역·도로 등 정북 일조 예외의 실제 공간 적용 분류', '지리적 정북·경계·부분 높이·공통 기준고 연결'],
    'BUILDING_SEPARATION':['마주보는 벽·창·측벽·동별 주된 개구부 및 특례 분류', '관할 조례의 각 항목 배율과 대체 연속 일조 방법 대조'],
}


def _fixed_height_section(section):
    # A reference to another article's height rule in the body does not make
    # a density, sunlight or clearance article a source for a fixed height cap.
    heading = _flat(section.get('article_title'))
    if any(word in heading for word in ('일조', '채광', '인동거리', '정북', '사선제한')):
        return False
    return any(word in heading for word in (
        '최고높이', '최대높이', '높이제한', '높이의제한', '높이의지정', '고도지구',
        '가로구역별높이', '장애물제한표면',
    ))


def _field(kind, candidates, sections, global_reasons):
    picks = [c for c in candidates if c['kind'] == kind]
    links = []
    for s in sections:
        clue = s.get('article_title','')+' '+s.get('view_text','')
        relevant = _fixed_height_section(s) if kind == 'HEIGHT' else any(t in clue for t in TOPICS[kind])
        if relevant:
            link = _source_ref(s['source'], s.get('article_title'))
            if link not in links:
                links.append(link)
    # Same clause observed in Eum and its original should display the original
    # first, but differing rows remain visible and are never averaged/minimized.
    picks.sort(key=lambda c:(0 if c['source'].get('provider') in ('ORDIN','LAW') else 1,
                             0 if c['source_condition_enabled'] else 1,c['clause']))
    distinct = {_digest({'value':c['value'],'policy':c['policy'],'zone':c['zone']}) for c in picks}
    scalar = _unique(c['value'] for c in picks if c['value'] is not None)
    reasons = list(global_reasons)
    conflicting = len(scalar) > 1
    if conflicting and kind == 'HEIGHT' and all(c['source'].get('plan_block') for c in picks):
        per_block = {}
        for candidate in picks:
            source = candidate['source']
            key = (source.get('plan_name'), source['plan_block'])
            per_block.setdefault(key, set()).add(candidate['value'])
        conflicting = any(len(values) > 1 for values in per_block.values())
    if conflicting:
        reasons.append('CONFLICTING_SOURCE_VALUES_NO_AUTOMATIC_MINIMUM')
    if picks:
        reasons.extend(picks[0]['unresolved_reasons'])
        if any(c['source_condition_enabled'] for c in picks) and len(distinct) == 1:
            status = 'BASE_CONDITION_IDENTIFIED'
        elif any(c['policy'] for c in picks):
            status = 'CONDITIONAL_FORMULA_IDENTIFIED'
        else:
            status = 'SOURCE_VALUE_IDENTIFIED'
    elif links:
        status = 'SOURCE_CONNECTED'
        reasons.append('APPLICABLE_VALUE_OR_COMPLETE_POLICY_NOT_DERIVED')
    else:
        status = 'SOURCE_MISSING'
        reasons.append('OFFICIAL_PROVISION_NOT_COLLECTED')
    if kind == 'HEIGHT':
        reasons.append('NO_VERIFIED_SITE_MAXIMUM_HEIGHT')
    if kind == 'BOUNDARY_SETBACK' and any('별표' in s.get('view_text','') for s in sections if '대지 안의 공지' in s.get('article_title','')):
        reasons.append('LOCAL_ORDINANCE_ANNEX_REQUIRED')
    reasons = _unique(reasons)
    derived = scalar[0] if len(scalar) == 1 else None
    if kind == 'HEIGHT' and any(c['status'] == 'PLAN_SOURCE_CONDITION_IDENTIFIED' for c in picks):
        # Even a single document row is not the selected parcel's height.
        derived = None
    policy = picks[0]['policy'] if picks and len(distinct) == 1 else None
    return LegalField(kind=kind,label=LABELS[kind],status=status,derived_value=derived,
        unit='percent' if kind in ('COVERAGE','FAR') else 'm' if kind == 'HEIGHT' else 'policy',
        policy=policy,candidates=picks,source_links=links,unresolved_reasons=reasons,
        source_condition_enabled=bool(picks and any(c['source_condition_enabled'] for c in picks) and len(distinct) == 1),
        next_actions=NEXT[kind]).model_dump()


def _transient_trace_summary(trace):
    """Expose trace evidence/snippets, not entire notice/PDF source bodies."""
    if isinstance(trace, list):
        return [_transient_trace_summary(x) for x in trace]
    if not isinstance(trace, dict):
        return trace
    return {k:_transient_trace_summary(v) for k,v in trace.items()
            if k not in {'body','view_text','raw_text','raw_html','raw_content','text','content','bytes','raw_bytes'}}


def _plan_candidates(trace):
    aliases={'coverage_pct':'COVERAGE','far_pct':'FAR','height_m':'HEIGHT','setback_m':'BOUNDARY_SETBACK'}
    result=[]
    for item in trace.get('numeric_candidates',[]):
        kind=aliases.get(item.get('kind'))
        value=item.get('value')
        if kind is None or isinstance(value,bool) or not isinstance(value,(int,float)):
            continue
        src=copy.deepcopy(item.get('source') or {})
        # A page number is meaningful only with the exact attachment hash.
        src.update({k:item.get(k) for k in ('page','document_sha256','text_sha256','scope','plan_name','plan_block') if item.get(k) is not None})
        clause=str(item.get('clause') or '지구계획 조서·지침 후보')[:1200]
        if item.get('page') is not None:
            clause='첨부 p.'+str(item['page'])+' · '+clause
        elif src.get('provider')=='EUM':
            clause='고시 본문 · '+clause
        policy={'format':'PLAN_CONDITION_CANDIDATE_1','scope':item.get('scope'),
                'conditions':item.get('conditions',[]),'plan_name':item.get('plan_name'),
                'applicability':'UNKNOWN'}
        result.append(LegalCandidate(kind=kind,value=float(value),
            unit='percent' if kind in ('COVERAGE','FAR') else 'm',policy=policy,
            source=src,clause=clause,excerpt=str(item.get('clause') or '')[:1800],
            status='PLAN_SOURCE_CONDITION_IDENTIFIED',
            unresolved_reasons=['PLAN_PARCEL_SCOPE_AND_CONDITION_REVIEW_REQUIRED',
                                'PLAN_CHANGE_CHAIN_AND_REFERENCE_DATE_REVIEW_REQUIRED']).model_dump())
    return result


def resolve_parcel_legal_conditions(collector, pnu, *, reference_date, planned_use,
                                   sheet=None, materials=None, fetch_originals=True, fetch_plan_trace=True, progress=None,
                                   research_height=False):
    """Produce a transient legal dossier. Never write project state or a DB.

    ``reference_date``/``planned_use`` are explicit inputs, including None; no
    hidden today/address fallback is used. Supplied server-fetched sheet and
    material responses can be reused within the same request only.
    """
    def stage(index, code, label):
        if progress:
            progress(index, code, label)
    stage(0, 'SHEET', '토지이음 갑지 조회')
    pnu_params(pnu)
    if reference_date is not None and _iso(reference_date) is None:
        raise ProviderError('LEGAL_REFERENCE_DATE','법규 기준일은 YYYY-MM-DD 형식이어야 합니다.',422)
    when = str(reference_date) if reference_date is not None else None
    sheet = copy.deepcopy(sheet) if sheet is not None else collector.parcel_sheet(pnu)
    if (sheet.get('pnu') != pnu or sheet.get('returned_pnu') != pnu or
        sheet.get('identity_status') != 'PNU_AND_VISIBLE_LOT_MATCHED'):
        raise ProviderError('EUM_PARCEL_MISMATCH','선택 필지와 갑지의 PNU·소재지 확인 결과가 다릅니다.',502)
    stage(1, 'MATERIALS', '갑지 지정사항의 규제법령집 조회')
    if materials is None:
        # The resolver retrieves the specific original articles below. The
        # planning-notice trace independently searches the official site address.
        materials = {'regulations': collect_materials(collector, sheet, 'regulations', include_mcp=False)}
        if not fetch_plan_trace:
            materials['notices'] = collect_materials(collector, sheet, 'notices')
    sources = _sources(materials)
    for source in sources:
        if source.get('provider') == 'EUM_ZONE':
            valid_ids = {pnu[:5]+':'+z['code'] for z in sheet.get('designations',[]) if z.get('code')}
            if source.get('record_id') not in valid_ids:
                raise ProviderError('LEGAL_PARCEL_MATERIAL_MISMATCH','갑지에 없는 지역지구의 규제법령집입니다.',422)
        for e in source.get('parcel_evidence', []):
            if e.get('pnu') != pnu:
                raise ProviderError('LEGAL_PARCEL_MATERIAL_MISMATCH','다른 필지의 연결 자료가 포함돼 있습니다.',422)
    sections = [part for source in sources for part in _sections(source)]
    stage(2, 'ORIGINALS', '관할 조례·상위 법령 원문 조회')
    originals, errors = _fetch_originals(collector,sheet,sections,
        checkpoint=lambda label:stage(2, 'ORIGINALS', label)) if fetch_originals else ([],[])
    sources.extend(originals)
    sections.extend(part for source in originals for part in _sections(source))
    district = district_status(sheet,sources)
    trace={'status':'NOT_REQUESTED','plans':[],'sources':[],'queries':[],'numeric_candidates':[],
           'blockers':[],'coverage':{'reason':'현재 갑지에서 계획 지정이 확인된 경우에 추적합니다. 계획 없음 판정은 아닙니다.'}}
    stage(3, 'PLAN', '해당 계획·지침·변경 고시와 첨부 조회')
    gpt_research = None
    seed_sources = [s for s in sources if s.get('provider') == 'EUM']
    if research_height and fetch_plan_trace:
        from .height_research import search_height
        from .height_source_check import eum_notice_id
        gpt_research = search_height(sheet, when, checkpoint=lambda:
            stage(3, 'HEIGHT_SEARCH', 'GPT가 지번·계획명으로 공식 고시와 획지별 최고높이 검색'))
        for lead in gpt_research['leads']:
            notice_id = eum_notice_id(lead['url'])
            if notice_id:
                # Only an identifier enters the ordinary collector. It obtains
                # the notice and checks identity/date from EUM independently.
                seed_sources.append({'provider':'EUM', 'record_id':notice_id, 'title':'도시관리계획 검색 후보'})
    if fetch_plan_trace:
        try:
            from .plan_tracking import collect_plan_trace
            options = {'checkpoint':lambda label:stage(3, 'PLAN', label)} if progress else {}
            trace=collect_plan_trace(collector,sheet,as_of=when,
                                     seed_sources=seed_sources, **options)
        except ImportError:
            trace.update(status='COLLECTOR_UNAVAILABLE',blockers=['PLAN_TRACE_COLLECTOR_UNAVAILABLE'])
        except ProviderError as exc:
            trace.update(status='FETCH_FAILED',blockers=[exc.code],error_message=exc.message)
    site_plan_reference = None
    if fetch_plan_trace:
        from .site_plan_height_reference import collect_site_height_reference
        site_plan_reference = collect_site_height_reference(sheet, when, on_fetch=lambda:
            stage(3, 'PLAN', '서울시보 변경 조서에서 해당 지번의 획지·최고높이 확인'))
    plan_evidence = trace
    if site_plan_reference:
        plan_evidence = dict(trace, numeric_candidates=[
            *trace.get('numeric_candidates', []), *site_plan_reference.get('numeric_candidates', [])])
    if gpt_research and gpt_research['leads']:
        from .height_source_check import check_height_lead, collect_linked_pdf_candidates
        stage(3, 'HEIGHT_CHECK', 'GPT가 찾은 근거와 공식 원문의 쪽·획지·최고값 대조')
        local_rows = list(plan_evidence.get('numeric_candidates', []))
        leads = gpt_research['leads']
        pending = [row for row in leads if check_height_lead(row, local_rows, as_of=when) != 'LOCAL_SOURCE_MATCH']
        local_rows.extend(collect_linked_pdf_candidates(pending, sheet, as_of=when))
        for lead in leads:
            lead['check'] = check_height_lead(lead, local_rows, as_of=when)
        # Retain the independently fetched observations in the transient dossier.
        # AI claim matches do not supply parcel/date applicability or row binding.
        plan_evidence = dict(plan_evidence, numeric_candidates=local_rows)
    stage(4, 'CONDITIONS', '필지별 조문·계획 기준과 남은 조건 정리')
    global_reasons = []
    if when is None:
        global_reasons.append('REFERENCE_DATE_REQUIRED')
    if not planned_use:
        global_reasons.append('PLANNED_USE_REQUIRED')
    if district['presence'] in ('DESIGNATED_ON_CURRENT_SHEET','OTHER_PLAN_DESIGNATION_REVIEW','UNKNOWN'):
        global_reasons.append('SITE_PLAN_PARCEL_DATE_AND_AMENDMENTS_REQUIRED')
    else:
        global_reasons.append('PLAN_NOT_IDENTIFIED_IS_NOT_ABSENCE_PROOF')
    zones = _zone_rows(sheet)
    if len(zones) != 1 or any(z['partial'] for z in zones):
        global_reasons.append('ZONE_SPATIAL_ALLOCATION_REQUIRED')
    # Non-zoning designations remain applicability inputs; social facilities,
    # military height and redevelopment restrictions must not disappear.
    restrictions = [z for z in sheet.get('designations',[]) if not any(z.get('code') == a.get('code') for a in zones)]
    if restrictions:
        global_reasons.append('OTHER_DESIGNATIONS_REQUIRE_APPLICABILITY_REVIEW')
    candidates = []
    for s in sections:
        candidates.extend(parse_percentage_conditions(s,sheet,when,planned_use))
        candidates.extend(parse_distance_conditions(s,sheet,when,planned_use))
    candidates.extend(_plan_candidates(plan_evidence))
    annexes=[]
    if fetch_originals:
        from .ordinance_annex import collect_boundary_annex
        seen_annex_sources=set()
        for source in originals:
            if source.get('provider')!='ORDIN' or source.get('record_id') in seen_annex_sources:
                continue
            if not any('대지안의공지' in _flat(s.get('article_title','')+s.get('view_text','')) and '별표' in s.get('view_text','') for s in _sections(source)):
                continue
            seen_annex_sources.add(source.get('record_id'))
            stage(4,'ANNEX','관할 건축 조례 대지 안의 공지 별표 조회')
            annex=collect_boundary_annex(collector,source,planned_use=planned_use)
            annexes.append(annex)
            if annex.get('rows'):
                candidates.append(LegalCandidate(kind='BOUNDARY_SETBACK',unit='policy',
                    policy={'format':'BOUNDARY_ANNEX_ROWS_1','rows':annex['rows']},
                    source={**_source_ref(source),**annex.get('source',{}),'reference':annex.get('reference') or source.get('reference')},
                    clause='별표 '+str(annex.get('annex_number',''))+' · 용도·경계별 공지',excerpt='',
                    unresolved_reasons=annex.get('unresolved_reasons',[])+['BOUNDARY_CLASSIFICATION_REQUIRED','PLAN_PARCEL_SCOPE_AND_CONDITION_REVIEW_REQUIRED']).model_dump())
            if len(annexes)>=2:break
    fields = {kind:_field(kind,candidates,sections,global_reasons) for kind in KINDS}
    from .height_restrictions import build_height_review
    height_review = build_height_review(sheet, originals, plan_evidence, reference_date=when,
                                        collection_errors=errors, research=gpt_research)
    # Hashing binds transient provenance; it is neither an approval signature
    # nor permission to persist the extracted values.
    result = {'format':'PARCEL_LEGAL_DOSSIER_1','version':VERSION,'pnu':pnu,
        'location':sheet.get('location'),'jurisdiction_code':pnu[:5],
        'sheet_reference':sheet.get('reference'),'sheet_acquired_at':sheet.get('acquired_at'),
        'sheet_status':sheet.get('status'),'reference_date':when,'planned_use':planned_use,
        'sheet_area_observation':{'pnu':pnu,'returned_pnu':sheet['returned_pnu'],
            'value_m2':sheet.get('viewed_area_m2'),'status':sheet.get('area_status'),
            'acquired_at':sheet.get('acquired_at'),'reference':sheet.get('reference')},
        'zones':zones,'other_designations':restrictions,'district_plan':district,'fields':fields,
        'plan_trace':_transient_trace_summary(trace), 'height_review':height_review,
        'site_plan_height_reference':_transient_trace_summary(site_plan_reference),
        'gpt_height_research':gpt_research,
        'source_observations':_transient_trace_summary(plan_evidence.get('numeric_candidates',[])),
        'plan_storey_candidates':[c for c in plan_evidence.get('numeric_candidates',[]) if c.get('kind')=='max_floors'],
        'sources':[_source_ref(s) for s in sources], 'collection_errors':errors,'boundary_annexes':annexes,
        'status':'SOURCE_CONDITIONS_IDENTIFIED' if candidates else 'SOURCE_REVIEW_REQUIRED',
        'calculation_enabled':False,'legal_status':'UNKNOWN','actual_approval':False,
        'retention':'TRANSIENT_ONLY','persistable':False,
        'scope':'필지별 공식 조문·정확 용도지역의 기본값/산식 확인. 지구계획·예외·경계·기준일 적용 확정은 각 항목에 표시.',
        'unresolved_reasons':_unique(global_reasons)}
    result['sha256'] = _digest(result)
    return result


def resolve_site_legal_conditions(collector, parcel_ids, *, reference_date, planned_use,
                                 sheets=None, materials=None, fetch_originals=True, fetch_plan_trace=True, progress=None,
                                 research_height=False):
    """Per-parcel results and explicit conflicts; no area weighting or minimum."""
    if not parcel_ids or len(parcel_ids) > 100 or len(set(parcel_ids)) != len(parcel_ids):
        raise ProviderError('LEGAL_PARCEL_SCOPE','중복 없는 선택 필지 1~100개가 필요합니다.',422)
    dossiers = []; failures = []
    for index, pnu in enumerate(parcel_ids):
        def report(completed, stage, label):
            if progress:
                progress({'percent':int(95*(index*5+completed)/(len(parcel_ids)*5)),
                          'stage':stage, 'label':f'필지 {index+1}/{len(parcel_ids)} · {label}'})
        pnu_params(pnu)
        try:
            dossiers.append(resolve_parcel_legal_conditions(collector,pnu,reference_date=reference_date,
                planned_use=planned_use,sheet=(sheets or {}).get(pnu),materials=(materials or {}).get(pnu),
                fetch_originals=fetch_originals,fetch_plan_trace=fetch_plan_trace,progress=report,research_height=research_height))
        except ProviderError as exc:
            failures.append({'pnu':pnu,'sheet_reference':sheet_url(pnu),'code':exc.code,'message':exc.message,'status':'FETCH_FAILED'})
        report(5, 'PARCEL_DONE', '필지 자료 조회 종료')
    fields = {}
    for kind in KINDS:
        rows = [{'pnu':d['pnu'],**d['fields'][kind]} for d in dossiers]
        values = _unique(row['derived_value'] for row in rows if row['derived_value'] is not None)
        fields[kind] = {'kind':kind,'label':LABELS[kind],'value':None,
            'derived_value':values[0] if len(values) == 1 and len(rows) == len(parcel_ids) and all(r['derived_value'] is not None for r in rows) else None,
            'status':'PER_PARCEL_CONFLICT' if len(values) > 1 else 'PER_PARCEL_REVIEW',
            'parcels':rows,'calculation_enabled':False,'legal_status':'UNKNOWN'}
    result = {'format':'SITE_LEGAL_DOSSIER_1','version':VERSION,'parcel_ids':list(parcel_ids),
        'reference_date':str(reference_date) if reference_date is not None else None,'planned_use':planned_use,
        'parcels':dossiers,'fields':fields,'failures':failures,'status':'PARTIAL' if failures else 'COLLECTED',
        'calculation_enabled':False,'legal_status':'UNKNOWN','actual_approval':False,
        'retention':'TRANSIENT_ONLY','persistable':False}
    result['sha256'] = _digest(result)
    return result
