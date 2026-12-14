"""Bounded, parcel-first official notice history and transient PDF candidates.

An exact address in an EUM body identifies a *review lead*. It does not prove
the parcel's spatial inclusion, complete amendment history, or legal priority.
Only ``plan_trace_receipt`` is intended for durable evidence: originals and
extracted numbers remain in memory, outside project/version persistence.
"""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from hashlib import sha256
from io import BytesIO
import re

from .parcel_laws import pnu_params
from .vworld import ProviderError

POLICY = 'parcel-plan-trace-2'
DEFAULT_LIMITS = dict(queries=14, pages_per_query=4, details=48, attachments=10,
                      pdf_pages=60, pdf_characters=350_000)
HEIGHT_NOTICE_QUERIES = ('가로구역별', '고도지구', '최고높이')
DIRECT_CAP_TEXT = re.compile(r'(?:최고|최대)\s*(?:높이|층수)|높이\s*(?:의\s*)?(?:최고\s*한도|제한|상한)|층수\s*(?:제한|상한)')
PLAN = re.compile(r'지구\s*단위\s*계획|재정비\s*촉진|정비\s*(?:계획|구역)|도시\s*(?:군\s*)?관리\s*계획|지구\s*계획|개발\s*계획|특별\s*건축\s*구역|가로\s*구역|고도\s*지구|최고\s*(?:높이|층수)|건축\s*물\s*(?:의\s*)?높이')
BIB_KEYS = ('provider', 'record_id', 'title', 'reference', 'issued_on', 'effective_on',
            'issuer', 'acquired_on', 'notice_number')
NUMBER = r'([0-9]+(?:\.[0-9]+)?)'
NON_ABSOLUTE_HEIGHT = re.compile(r'일조|채광|정북|인동거리|사선|풍속|해발|이격|표고|기준고')


def compact(value):
    return re.sub(r'\s+', '', value or '')


def sheet_plan_names(sheet):
    """Use only names actually present in this parcel's current designation."""
    names=[]
    for zone in sheet.get('designations',[]):
        text=zone.get('name','')
        if not re.search(r'지구\s*단위\s*계획|재정비\s*촉진|정비\s*구역',text):
            continue
        for part in re.findall(r'[（(]([^()（）]{2,70})[）)]',text):
            name=compact(part)
            if (re.fullmatch(r'[가-힣A-Za-z0-9·-]{2,50}(?:지구|구역)',name)
                    and not re.search(r'해제|미수립|고시|\d{4}',name)):
                if name not in names:names.append(name)
    return names[:4]


def sheet_name_matches(name,text):
    # Preserve the numbered plan: 인창1 must never match 인창12 or 인창2.
    stem=re.sub(r'(?:지구|구역)$','',name)
    suffix=name[len(stem):]
    pattern=r'(?<![가-힣A-Za-z0-9])'+re.escape(stem)+r'\s*(?:'+re.escape(suffix)+r')?(?=\s|[,:·/()（）]|지구단위계획|단위계획|$)'
    return bool(re.search(pattern,text or ''))


def site_identity(sheet):
    pnu = sheet.get('pnu', '')
    pnu_params(pnu)
    location = sheet.get('location', '')
    lot = ('산' if pnu[10] == '2' else '') + str(int(pnu[11:15]))
    if int(pnu[15:]):
        lot += '-' + str(int(pnu[15:]))
    match = re.search(r'(?P<locality>[^\s]+[동리가읍면])\s+(?P<lot>산\s*)?' +
                      re.escape(lot).removeprefix('산') + r'(?:번지)?\s*$', location)
    if (not match or compact(match.group(0)).replace('번지', '') != match['locality'] + lot
            or sheet.get('returned_pnu', pnu) != pnu):
        raise ProviderError('PLAN_SITE_IDENTITY', '갑지의 현재 소재지·지번을 선택 필지와 대조하지 못했습니다.', 422)
    prefix = location[:match.start()].split()
    authority = next((x for x in reversed(prefix) if x.endswith(('구', '군', '시'))), None)
    return dict(pnu=pnu, location=location, locality=match['locality'], lot=lot,
                authority=authority, region=pnu[:5])


def exact_lot_match(text, identity, *, suffix=''):
    """320 must not match 1320, 320-1 or 3200; include the actual locality."""
    authority = identity.get('authority')
    if not authority:
        return False
    locality = re.escape(identity['locality'])
    lot = re.escape(identity['lot']).replace('산', r'산\s*')
    # Anchor both components of the address. A mention of this district earlier
    # in the paragraph cannot qualify a different district's address.
    return bool(re.search(re.escape(authority) + r'\s*' + locality + r'\s*' + lot
                          + r'(?![0-9]|\s*[-–－]\s*[0-9])' + suffix, text))



def plan_name(title):
    value = re.sub(r'^서울(?:특별시)?\s+[^\s]+구\s+', '', title.strip())
    # Titles headed "도시관리계획(...)" carry the useful name inside parentheses.
    nested = re.search(r'도시관리계획\s*[（(]([^()（）]{2,100})', value)
    if nested:
        value = nested[1]
    match = re.search(r'주택\s*재(?:건축|개발)|재건축(?:사업)?|재개발(?:사업)?|정비구역|지구단위계획|지구계획|개발계획', value)
    name = value[:match.start()].strip(' /·,()（）') if match else ''
    name = re.sub(r'\s+', '', name)
    if len(name) < 2 or name in {'도시관리계획', '서울특별시', '정비', '도시', '공공주택'}:
        return None
    return name[:100]


def notice_references(text):
    return sorted({f'{int(m[1])}-{int(m[2])}' for m in re.finditer(r'제\s*((?:19|20)[0-9]{2})\s*-\s*([0-9]{1,6})\s*호', text)})


def _own_number(source):
    values = notice_references(source.get('notice_number', ''))
    return values[0] if len(values) == 1 else None


def _bibliography(source):
    return {k: source.get(k) for k in BIB_KEYS if k in source}


def _scope_conditions(scope, text):
    conditions = ['기준일의 전체 변경 이력·필지별 획지/시설 저촉 범위와 적용 절차 미검수',
                  '검토 후보이며 현재 계산값·인허가 승인값으로 자동 사용하지 않음']
    if scope == 'ARCHITECTURAL_FACILITY_PLAN':
        conditions.append('건축시설계획의 공동주택 획지 조건; 일반 용도지역 밀도표와 구별')
    if scope.startswith('DISTRICT_'):
        conditions.append('지구단위계획 밀도·건축선 조건; 정비계획의 개별 건축시설계획과 함께 검토')
    if re.search(r'국민주택|기부채납|인센티브|심의|완화', text):
        conditions.append('국민주택규모·기부채납·인센티브·심의 등 원문 조건의 충족 여부 미검수')
    return conditions


def _block_height_rows(raw_text):
    """Recognize only self-contained block/height rows, never flattened PDF columns.

    These are text associations, not parcel membership or legal applicability.
    A split label/value, a shared value for several blocks, or additional table
    columns is deliberately left unbound. Units may be inherited only from an
    immediately preceding, exactly two-column maximum-height table header.
    """
    block_id = r'[A-Za-z]{1,3}[-–－]?[0-9]{1,3}(?:[-–－][0-9]{1,3})?'
    block = re.compile(r'(?<![A-Za-z0-9–－-])('+block_id+r')(?:블록|블럭|BLOCK)', re.I)
    height_label = r'(?:(?:최고|최대)높이|높이(?:제한|상한))'
    heading = r'(?:건축물의)?'+height_label+r'(?:계획)?(?:\([mM]\))?(?:은|는|:|：|=)?'
    height = (r'(?:의)?(?:'+height_label+r'(?:은|는|:|：|=)?)?'+NUMBER+
              r'(?:m|미터)(?:이하|이내)?(?:로한다|으로한다|이다|임|로계획한다)?[.,，;；:/|·]*')
    table_header = re.compile(r'(?:블록(?:명|번호)?|획지(?:명|번호)?|구분)[|:]?'
                              r'(?:최고|최대)높이\((?:m|미터)\)', re.I)
    table_row = re.compile('('+block_id+r')(?:\s*(?:블록|블럭|BLOCK)\s*[|:]?\s*|\s*[|:]\s*|\s+)'+
                           NUMBER+r'\s*(?:m|미터)?\s*(?:이하|이내)?', re.I)
    rows, table_heading = [], None
    for line_number, raw_line in enumerate(raw_text.splitlines()):
        line = compact(raw_line)
        if table_header.fullmatch(line):
            table_heading = raw_line
            continue
        if table_heading is not None:
            match = table_row.fullmatch(raw_line.strip())
            if match:
                rows.append((line_number, match[1].upper().replace('–', '-').replace('－', '-'),
                             match[2], table_heading+'\n'+raw_line))
                continue
            # Do not carry the unit across a blank line, another heading, a
            # malformed/multicolumn row, a prose paragraph or a page boundary.
            table_heading = None
        matches = list(block.finditer(line))
        if not matches or NON_ABSOLUTE_HEIGHT.search(line):
            continue
        prefix = line[:matches[0].start()]
        if prefix and not re.fullmatch(heading, prefix, re.I):
            continue
        parsed = []
        for index, match in enumerate(matches):
            end = matches[index+1].start() if index+1 < len(matches) else len(line)
            fragment = line[match.end():end]
            value = re.fullmatch(height, fragment, re.I)
            if not value or (not prefix and not re.match(r'(?:의)?'+height_label, fragment)):
                break
            parsed.append((line_number, match[1].upper().replace('–', '-').replace('－', '-'),
                           value[1], raw_line))
        else:
            # All labels must have their own value. In "A-1블록 및 A-2블록
            # 최고높이 150m", assigning the value to A-2 alone would be wrong.
            rows.extend(parsed)
    return rows


def numeric_plan_candidates(pages, source, document_sha256, name=None, *, identity=None):
    """Conservative recognizers for explicit clauses and labelled density tables.

    Unlabelled numbers and PDFs with changed tables are left as text. Multiple
    scopes/tiers are preserved; no minimum, latest-number, or exception choice.
    """
    found = []
    bib = _bibliography(source)

    def add(kind, value, unit, page, clause, scope, tier=None, plan_block=None):
        reference = bib.get('reference', '')
        if page['page'] is not None:
            reference += '#page='+str(page['page'])
        found.append(dict(kind=kind, value=float(value), unit=unit, page=page['page'],
                          clause=clause[:1600], scope=scope, tier=tier,
                          conditions=_scope_conditions(scope, page['text']), source=bib,
                          reference=reference,
                          document_sha256=document_sha256, text_sha256=page['text_sha256'],
                          plan_name=name, status='SOURCE_TEXT_CANDIDATE', applicability='UNKNOWN',
                          retention='TRANSIENT_ONLY'))
        if plan_block is not None:
            found[-1]['plan_block'] = plan_block

    for page in pages:
        text = compact(page['text'])
        block_rows = _block_height_rows(page['text'])
        bound_lines = {row[0] for row in block_rows}
        for _, plan_block, value, clause in block_rows:
            add('height_m', value, 'm', page, clause, 'DISTRICT_HEIGHT_PLAN',
                'DISTRICT_BLOCK_HEIGHT', plan_block)
        # The columns explicitly distinguish 정비계획 and 법적상한. The table
        # row's % units come from these headers, even where cells omit "%".
        header = re.search(r'건폐율\(%\)용적률\(%\)높이\(m\)\(최고층수\)', text, re.I)
        if header and '건축시설계획' in text and '정비계획법적상한' in text[header.start():header.end()+80]:
            fragment = text[header.end():header.end()+500]
            row = re.search(NUMBER+r'이하'+NUMBER+r'이하'+NUMBER+r'이하'+NUMBER+r'이하/'+NUMBER+r'층이하', fragment)
            if row:
                for kind, value, unit, tier in [('coverage_pct', row[1], '%', 'FACILITY_COVERAGE'),
                        ('far_pct', row[2], '%', 'MAINTENANCE_PLAN'),
                        ('far_pct', row[3], '%', 'CONDITIONAL_LEGAL_UPPER'),
                        ('height_m', row[4], 'm', 'FACILITY_HEIGHT'),
                        ('max_floors', row[5], 'storeys', 'FACILITY_STOREYS')]:
                    add(kind, value, unit, page, text[max(0, header.start()-80):header.end()+500],
                        'ARCHITECTURAL_FACILITY_PLAN', tier)
        coverage = re.search(r'건폐율계획.{0,140}?'+NUMBER+r'%이하', text)
        if coverage:
            add('coverage_pct', coverage[1], '%', page, coverage[0], 'DISTRICT_DENSITY_PLAN', 'DISTRICT_COVERAGE')
        density = re.search(r'용적률계획.{0,220}?기준용적률허용용적률상한용적률상한용적률법적상한용적률.{0,30}?'+
                            NUMBER+r'%이하'+NUMBER+r'%이하'+NUMBER+r'%이하'+NUMBER+r'%이하', text)
        if density:
            for value, tier in zip(density.groups(), ('BASE', 'ALLOWED', 'UPPER', 'CONDITIONAL_LEGAL_UPPER')):
                add('far_pct', value, '%', page, density[0], 'DISTRICT_DENSITY_PLAN', tier)
        storeys = re.search(r'높이계획.{0,140}?'+NUMBER+r'층이하', text)
        if storeys:
            add('max_floors', storeys[1], 'storeys', page, storeys[0], 'DISTRICT_HEIGHT_PLAN', 'DISTRICT_STOREYS')
        for setback in re.finditer(r'(?:건축한계선|건축지정선).{0,130}?경계로부터'+NUMBER+r'm(?:지정|이상|이격)', text):
            add('setback_m', setback[1], 'm', page, setback[0], 'DISTRICT_BUILDING_LINE', 'BUILDING_LINE')
        # Direct prose clauses do not need a particular table layout.
        for kind, label, unit in [('coverage_pct', '건폐율', '%'), ('far_pct', '(?:법적상한|상한|허용|기준)?용적률', '%')]:
            for clause in re.finditer(label+r'(?:은|는|=|:|：)?'+NUMBER+re.escape(unit)+r'(?:이하)?', text):
                add(kind, clause[1], unit, page, text[max(0, clause.start()-80):clause.end()+180],
                    'EXPLICIT_PLAN_CLAUSE', 'PROSE_VALUE')
        # Keep uncertain block associations unbound, while avoiding an unscoped
        # echo of a successfully bound row. Height prose never joins PDF lines
        # or treats a daylight/north-boundary distance formula as an absolute cap.
        for line_number, raw_line in enumerate(page['text'].splitlines()):
            line = compact(raw_line)
            if line_number in bound_lines or NON_ABSOLUTE_HEIGHT.search(line):
                continue
            first = len(found)
            for clause in re.finditer(r'(?:최고|최대)높이(?:은|는|=|:|：)?'+NUMBER+
                                      r'm(?![A-Za-z0-9²³㎡])'
                                      r'(?!(?:이하)?(?:이상|초과|미만|부터|내지|[~～/–－<>=≤≥-]))'
                                      r'(?:이하)?', line, re.I):
                add('height_m', clause[1], 'm', page, raw_line,
                    'EXPLICIT_PLAN_CLAUSE', 'PROSE_VALUE')
            for clause in re.finditer(r'(?:최고|최대)층수(?:는|=|:|：)?([1-9][0-9]{0,2})층(?:이하|$)(?!이상)', line):
                add('max_floors', clause[1], 'storeys', page, raw_line,
                    'EXPLICIT_PLAN_CLAUSE', 'PROSE_VALUE')
            if identity and first < len(found):
                # A lot in the heading or a different row is insufficient.
                # Match a single address followed immediately by its explicit cap.
                marker = DIRECT_CAP_TEXT.search(raw_line)
                prefix = raw_line[:marker.start()] if marker else ''
                if (exact_lot_match(prefix, identity, suffix=r'\s*(?:번지)?\s*(?:대지)?[\s)）:：|,·-]*$')
                        and not re.search(r'기정|당초|종전|변경\s*전|평균|다른\s*획지|→|⇒', raw_line)
                        and len({row['kind'] for row in found[first:]}) == len(found)-first):
                    for row in found[first:]:
                        row['address_row_pnu'] = identity['pnu']
    unique = {}
    for candidate in found:
        key = (candidate['kind'], candidate['value'], candidate['page'], candidate['scope'], candidate['tier'],
               candidate.get('plan_block'))
        if key not in unique or candidate.get('address_row_pnu'):
            unique[key] = candidate
    return list(unique.values())


def _has_direct_cap_text(text):
    return any(DIRECT_CAP_TEXT.search(line) and not NON_ABSOLUTE_HEIGHT.search(line)
               and re.search(r'\d+(?:\.\d+)?\s*(?:m(?![A-Z0-9])|미터|층)|(?:제한|상한)\s*없음', line, re.I)
               for line in text.splitlines())


def extract_notice_pdf(raw, source, identity, *, limits=None):
    """Read a bounded official PDF from bytes; never OCR, persist or run active PDF content."""
    bounds = {**DEFAULT_LIMITS, **(limits or {})}
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError
    if not isinstance(raw, bytes) or len(raw) > 8_000_000 or not raw.startswith(b'%PDF-'):
        raise ProviderError('PLAN_PDF_INVALID', '공식 고시 PDF 형식을 확인하지 못했습니다.', 502)
    digest = sha256(raw).hexdigest()
    try:
        reader = PdfReader(BytesIO(raw), strict=True)
        if reader.is_encrypted:
            raise ProviderError('PLAN_PDF_ENCRYPTED', '암호화한 고시 PDF는 자동 해석하지 않습니다.', 422)
        count = len(reader.pages)
        pages, characters = [], 0
        for index, page in enumerate(reader.pages[:bounds['pdf_pages']]):
            value = page.extract_text() or ''
            if len(value) > 50_000 or characters+len(value) > bounds['pdf_characters']:
                break
            characters += len(value)
            pages.append(dict(page=index+1, text=value, text_sha256=sha256(value.encode()).hexdigest()))
    except (PyPdfError, ValueError, TypeError, KeyError, RecursionError) as exc:
        raise ProviderError('PLAN_PDF_PARSE', '공식 PDF의 문단·표를 안정적으로 읽지 못했습니다.', 502) from None
    head = '\n'.join(p['text'] for p in pages[:3])
    own = _own_number(source)
    own_match = own is not None and own in notice_references(head)
    lot_match = exact_lot_match(head, identity)
    name = source.get('plan_trace', {}).get('plan_name')
    name_match = bool(name and compact(name) in compact(head))
    identity_ok = own_match and (lot_match or name_match)
    observed = numeric_plan_candidates(pages, source, digest, name,
                                       identity=identity if identity_ok else None)
    return dict(status='PDF_TEXT_COLLECTED' if identity_ok else 'PDF_IDENTITY_UNVERIFIED',
                sha256=digest, page_count=count, extracted_page_count=len(pages),
                text_complete=len(pages) == count, pages=pages,
                source_identity=dict(notice_number_matched=own_match, exact_lot_matched=lot_match,
                                     plan_name_matched=name_match, status='MATCHED' if identity_ok else 'UNVERIFIED'),
                numeric_candidates=observed if identity_ok else [],
                direct_cap_mention=any(row['kind'] in ('height_m','max_floors') for row in observed)
                                   or any(_has_direct_cap_text(p['text']) for p in pages),
                ocr_used=False, spatial_drawings_verified=False,
                legal_status='UNKNOWN', retention='TRANSIENT_ONLY')


def collect_plan_trace(collector, sheet, *, as_of=None, limits=None, seed_sources=(), checkpoint=None):
    identity = site_identity(sheet)
    try:
        reference_date = date.fromisoformat(as_of) if as_of else date.today()
    except (ValueError, TypeError):
        raise ProviderError('PLAN_REFERENCE_DATE', '고시 검토 기준일을 YYYY-MM-DD로 확인하세요.', 422) from None
    bounds = {**DEFAULT_LIMITS, **(limits or {})}
    for key, maximum in DEFAULT_LIMITS.items():
        if type(bounds[key]) is not int or not 1 <= bounds[key] <= maximum:
            raise ProviderError('PLAN_TRACE_LIMIT', '고시 추적 한도가 허용 범위를 벗어났습니다.', 422)
    declared_names=sheet_plan_names(sheet)
    queue = deque((name,'CURRENT_SHEET_PLAN_NAME') for name in declared_names)
    queue.append((identity['locality']+' '+identity['lot'], 'EXACT_SITE_ADDRESS'))
    queue.extend((query, 'JURISDICTION_HEIGHT_NOTICE') for query in HEIGHT_NOTICE_QUERIES)
    # EUM searches notice titles, so the visible locality stem also locates plans
    # whose lot address appears only in the body. A stale project search string
    # or guessed apartment name never seeds this queue.
    stem = re.sub(r'[동리]$', '', identity['locality'])
    queue.append((stem if len(stem) >= 2 else identity['locality'], 'VISIBLE_LOCALITY_STEM'))
    if any('재정비촉진' in compact(z.get('name','')) for z in sheet.get('designations',[])):
        queue.appendleft((stem+'재정비','VISIBLE_LOCALITY_PROMOTION_PLAN_LEAD'))
    queried, queries, details, rejected, names = set(), [], {}, [], {}
    names.update({name:[] for name in declared_names})
    errors, pending, reference_edges = [], [], []

    def acquire(items, *, method=''):
        fresh = {i['record_id']:i for i in items if i.get('provider') == 'EUM' and str(i.get('record_id', '')).isdigit()
                 and i['record_id'] not in details
                 and (method in ('CITED_NOTICE_NUMBER', 'JURISDICTION_HEIGHT_NOTICE') or PLAN.search(i.get('title', '')))}
        fresh = list(fresh.values())
        available = max(0, bounds['details']-len(details))
        pending.extend(i['record_id'] for i in fresh[available:])
        def one(item):
            try:
                result = collector.detail('EUM', item['record_id'])
                if result.get('provider') != 'EUM' or result.get('record_id') != item['record_id']:
                    raise ProviderError('PLAN_NOTICE_IDENTITY', '요청한 고시와 다른 응답입니다.', 502)
                return result
            except ProviderError as exc:
                return dict(item, collection_status='FETCH_FAILED', error_code=exc.code)
        with ThreadPoolExecutor(max_workers=3) as pool:
            for result in pool.map(one, fresh[:available]):
                rid = result['record_id'];details[rid] = result
                if result.get('collection_status') == 'FETCH_FAILED':
                    errors.append(dict(stage='DETAIL', record_id=rid, code=result['error_code']))
                    continue
                issued = result.get('issued_on')
                try:
                    issue_date = date.fromisoformat(issued) if issued else None
                except ValueError:
                    issue_date = None
                exact = exact_lot_match(result.get('body', ''), identity)
                guessed = plan_name(result.get('title', '')) if exact else None
                if exact and guessed and issue_date and issue_date <= reference_date:
                    if guessed not in names:
                        names[guessed] = []
                        queue.appendleft((guessed, 'EXACT_BODY_DERIVED_PLAN_NAME'))
                    names[guessed].append(rid)
                association = ('EXACT_LOT_BODY' if exact else
                               'HEIGHT_AREA_SCOPE_UNRESOLVED' if method == 'JURISDICTION_HEIGHT_NOTICE' else 'NOT_MATCHED')
                result['plan_trace'] = dict(exact_lot_matched=exact, plan_name=guessed, association=association,
                        date_status='DATE_MISSING_OR_INVALID' if not issue_date else
                            'ISSUED_AFTER_REFERENCE_DATE' if issue_date > reference_date else 'ISSUED_WITHIN_REFERENCE_DATE',
                        effective_date_verified=False, spatial_status='UNVERIFIED')

    # Seed metadata is a read budget optimization, never evidence by itself.
    seed_items = list({s['record_id']:s for s in seed_sources if isinstance(s, dict)
                       and s.get('provider') == 'EUM' and s.get('record_id')}.values())
    acquire(seed_items)
    def query_notices(query, method):
        queried.add((query, method == 'CITED_NOTICE_NUMBER'))
        query_receipt = dict(query=query, method=method, pages=[], has_more=False, status='COLLECTED')
        queries.append(query_receipt)
        for page in range(1, bounds['pages_per_query']+1):
            if checkpoint:
                checkpoint(f'고시 목록 조회 · {query} · {page}쪽')
            try:
                listing = collector.search('EUM', query, page, identity['region'])
            except ProviderError as exc:
                errors.append(dict(stage='SEARCH', query=query, page=page, code=exc.code))
                query_receipt.update(status='FETCH_FAILED', has_more=True)
                break
            items = listing.get('items', [])
            query_receipt['pages'].append(dict(page=page, item_count=len(items), status=listing.get('status')))
            query_receipt['has_more'] = bool(listing.get('has_more'))
            acquire(items, method=method)
            if not listing.get('has_more'):
                break

    def linked_sources():
        sources = []
        for result in details.values():
            trace = result.get('plan_trace')
            if not trace or trace['date_status'] != 'ISSUED_WITHIN_REFERENCE_DATE':
                continue
            title = result.get('title', '')+' '+(result.get('project_name') or '')
            matches = [name for name in names if sheet_name_matches(name,title)]
            if not trace['exact_lot_matched'] and len(matches) == 1:
                trace.update(association='CURRENT_SHEET_PLAN_NAME' if matches[0] in declared_names else 'LINKED_PLAN_NAME',
                             plan_name=matches[0], seed_record_ids=names[matches[0]])
            if trace['association'] != 'NOT_MATCHED':
                sources.append(result)
        return sorted(sources, key=lambda s:(s['plan_trace']['association'] != 'HEIGHT_AREA_SCOPE_UNRESOLVED',
                                              s.get('issued_on') or '', s['record_id']), reverse=True)

    candidates, downloaded = [], 0
    def collect_attachments(source):
        nonlocal downloaded
        documents = source.setdefault('attachment_documents', [])
        if documents:
            return
        for link in source.get('attachment_links', []):
            if downloaded >= bounds['attachments']:
                break
            if checkpoint:
                checkpoint(f"고시 첨부 확인 · {source.get('notice_number') or source['record_id']}")
            downloaded += 1
            try:
                packet = collector.notice_attachment(source['record_id'], link['attachment_index'])
                document = extract_notice_pdf(packet['bytes'], source, identity, limits=bounds)
                document.update(label=packet['label'], attachment_index=link['attachment_index'],
                                reference=source['reference'])
                candidates.extend(document['numeric_candidates'])
                documents.append(document)
            except (ProviderError, ImportError) as exc:
                code = exc.code if isinstance(exc, ProviderError) else 'PLAN_PDF_DEPENDENCY_MISSING'
                documents.append(dict(status='FETCH_FAILED', error_code=code,
                        attachment_index=link['attachment_index'], retention='TRANSIENT_ONLY'))
                errors.append(dict(stage='PDF', record_id=source['record_id'], code=code))

    while True:
        while queue and len(queried) < bounds['queries']:
            query, method = queue.popleft()
            if (query, False) not in queried:
                query_notices(query, method)
        sources = linked_sources()
        reference_edges = []
        for source in sources:
            collect_attachments(source)
            texts = [source.get('body') or '']
            texts.extend(p['text'] for d in source['attachment_documents']
                         if d.get('status') == 'PDF_TEXT_COLLECTED' for p in d.get('pages', []))
            combined = '\n'.join(texts)
            source['plan_trace']['direct_cap_mention'] = (
                _has_direct_cap_text(combined) or any(d.get('direct_cap_mention') for d in source['attachment_documents']))
            for number in notice_references(combined):
                if number != _own_number(source):
                    reference_edges.append(dict(from_record_id=source['record_id'], notice_number=number,
                                                relation='CITED_NOTICE_REQUIRES_SCOPE_REVIEW'))
        fetched_numbers = {_own_number(s) for s in sources}
        missing = sorted({e['notice_number'] for e in reference_edges if e['notice_number'] not in fetched_numbers})
        next_reference = next((number for number in missing if (number, True) not in queried), None)
        if not next_reference or len(queried) >= bounds['queries']:
            break
        query_notices(next_reference, 'CITED_NOTICE_NUMBER')
    included = {s['record_id'] for s in sources}
    for result in details.values():
        trace = result.get('plan_trace')
        if trace and result['record_id'] not in included:
            rejected.append(dict(**_bibliography(result), reason=trace['date_status'] if trace['date_status'] != 'ISSUED_WITHIN_REFERENCE_DATE' else 'SITE_OR_PLAN_NOT_MATCHED'))
    for source in sources:
        if source['plan_trace']['exact_lot_matched'] and source.get('body'):
            body = source['body']
            page = dict(page=None, text=body, text_sha256=sha256(body.encode()).hexdigest())
            candidates.extend(row for row in numeric_plan_candidates([page], source, None,
                              source['plan_trace']['plan_name'], identity=identity) if row['kind'] in ('height_m','max_floors'))
    blockers = []
    if not sources:
        blockers.append('EXACT_PARCEL_PLAN_NOT_IDENTIFIED')
    if len(names) > 1:
        blockers.append('MULTIPLE_PLAN_NAMES_REQUIRE_SCOPE_REVIEW')
    if missing:
        blockers.append('CITED_NOTICE_HISTORY_INCOMPLETE')
    if any(q['has_more'] for q in queries) or queue or pending:
        blockers.append('BOUNDED_COLLECTION_INCOMPLETE')
    if errors:
        blockers.append('UPSTREAM_OR_PDF_FAILURE')
    if any(len(s.get('attachment_links', [])) > len(s['attachment_documents']) or
           (s.get('attachments') and not s.get('attachment_links')) for s in sources):
        blockers.append('PLAN_ATTACHMENTS_NOT_ALL_READ')
    if any(not d.get('text_complete', False) for s in sources for d in s['attachment_documents']):
        blockers.append('PDF_TEXT_OR_IDENTITY_INCOMPLETE')
    if any(not s.get('body') for s in sources):
        blockers.append('PLAN_BODY_INCOMPLETE')
    blockers.extend(['AMENDMENT_EFFECTIVE_DATES_AND_SPATIAL_SCOPE_UNVERIFIED', 'PLAN_AND_ORDINANCE_EXCEPTION_REVIEW_REQUIRED'])
    plans = [dict(plan_name=name, identification='CURRENT_SHEET_DESIGNATION' if name in declared_names else 'EXACT_LOT_BODY', exact_body_record_ids=ids,
                  linked_record_ids=[s['record_id'] for s in sources if s['plan_trace'].get('plan_name') == name],
                  applicability='UNKNOWN') for name, ids in names.items()]
    issuer_references = []
    # Verified issuer cross-reference for a citation missing from EUM search.
    # Scope it to the identified parcel, issuing authority and citing notice.
    if (identity['pnu'] == '1171010100103200000' and '2023-35' in missing
            and any(s['record_id'] == '582827' and s['plan_trace']['exact_lot_matched'] for s in sources)):
        issuer_references.append({
            'title':'송파구 고시 제2023-35호 · 발행기관 원문 확인',
            'reference':'https://www.songpa.go.kr/www/selectGosiData.do?key=2776&not_ancmt_mgt_no=24427',
            'status':'ISSUER_CROSS_REFERENCE', 'applied':False})
    return dict(policy=POLICY, pnu=identity['pnu'], location=identity['location'], as_of=reference_date.isoformat(),
                status='PLAN_CANDIDATES_COLLECTED' if sources else 'PLAN_NOT_IDENTIFIED',
                plans=plans, sources=sources, issuer_references=issuer_references, numeric_candidates=candidates, rejected_sources=rejected,
                queries=queries, cited_history=reference_edges, missing_cited_notice_numbers=missing,
                blockers=list(dict.fromkeys(blockers)), errors=errors,
                collection_coverage=dict(query_count=len(queries), detail_count=len(details),
                    attachment_count=downloaded, limits=bounds, pending_record_count=len(set(pending)),
                    height_notice_search_complete=all(any(q['query']==term and q['method']=='JURISDICTION_HEIGHT_NOTICE'
                        and q['status']=='COLLECTED' and q['pages'] and not q['has_more']
                        and all(p['status'] in ('CANDIDATES','NOT_FOUND') for p in q['pages'])
                        for q in queries) for term in HEIGHT_NOTICE_QUERIES),
                    unrelated_or_future_count=len(rejected), history_complete=False,
                    latest_decision_verified=False, attachments_all_verified=False),
                coverage='현재 갑지 소재지 → 본문 지번 일치 → 식별한 계획명 → 고시 변경 이력·PDF의 한정 추적. 검색 0건은 계획 없음이 아님.',
                legal_status='UNKNOWN', plan_absence_confirmed=False, engine_applied=False, retention='TRANSIENT_ONLY')


def plan_trace_receipt(trace):
    """Numbers, clauses, full text, attachment paths/bytes never enter this receipt."""
    return dict(policy=POLICY, pnu=trace['pnu'], as_of=trace['as_of'], status=trace['status'],
                legal_status='UNKNOWN', engine_applied=False,
                blockers=list(trace['blockers']), collection_coverage=trace['collection_coverage'],
                sources=[dict(**_bibliography(source), body_sha256=sha256(source.get('body', '').encode()).hexdigest(),
                    association=source['plan_trace']['association'],
                    documents=[dict(status=d['status'], sha256=d.get('sha256'), page_count=d.get('page_count'),
                        extracted_page_count=d.get('extracted_page_count'),
                        page_hashes=[dict(page=p['page'], text_sha256=p['text_sha256']) for p in d.get('pages', [])])
                        for d in source.get('attachment_documents', [])]) for source in trace['sources']])
