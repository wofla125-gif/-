"""Transient, version-aware municipal boundary-setback annex collection.

The official page/list binds an original annex link to an exact ordinance
record. The MCP's text extractor accepts a *name*, not that record ID: its rows
remain unbound candidates. Neither the link nor text makes a site policy.
No source body, document bytes, extracted row or caller state is persisted.
"""
from __future__ import annotations

import hashlib
import json
import re
from urllib.parse import urlencode

from .law_sources import Page
from .vworld import ProviderError

VERSION = 'municipal-boundary-annex-2'
ORIGIN = 'https://www.law.go.kr/LSW/'
MAX_ANNEX_TEXT = 160_000
SCOPES = ('BUILDING_LINE', 'ADJACENT_BOUNDARY')


def _flat(value):
    return re.sub(r'\s+', '', value or '')


def _fail(code, message):
    return ProviderError(code, message, 502)


def _hidden(root, name):
    values = [n.attrs.get('value', '') for n in root.find('input') if n.attrs.get('id') == name]
    return values[0] if len(values) == 1 else None


def _text(value):
    return Page(value).root.text() if '<' in value and '>' in value else value


def _housing_target(value):
    return bool(re.match(r'^(?:[가-힣]\.)?공동주택', _flat(value)))


def _annex_link(collector, rid, number):
    # The left-hand 별표/서식 tab uses this version-specific tree.
    try:
        raw = collector.request(ORIGIN+'ordinJoListTreeRInc.do', {'ordinSeq':rid, 'section':'By'})
    except ProviderError:
        raw = collector.request(ORIGIN+'ordinBylListR.do', {'ordinSeq':rid})
        links = []
        for link in Page(raw.decode('utf-8')).root.find('a'):
            call = re.fullmatch(r"(?:javascript:)?showDetailOrdinByl\('([0-9]{1,12})','"+re.escape(rid)+r"'\);return false;", link.attrs.get('onclick', ''))
            if call and re.match(r'^\[별표'+re.escape(number)+r'\]', _flat(link.text())) and '대지안의공지' in _flat(link.text()):
                links.append((call[1], link.text()))
        return raw, links
    entries = json.loads(raw)
    if not isinstance(entries, list):
        raise _fail('ANNEX_LIST_FORMAT', '조례의 별표/서식 목록 형식을 확인하지 못했습니다.')
    return raw, [(row['bylSeq'], f'[별표 {number}] {row["bylTtl"]}') for row in entries
                 if isinstance(row, dict) and row.get('bylClsNm') == '별표'
                 and row.get('bylNo') == number.zfill(4) and row.get('bylBrNo') == '00'
                 and not row.get('delDate')
                 and re.fullmatch(r'[0-9]{1,12}', str(row.get('bylSeq', '')))
                 and isinstance(row.get('bylSeq'), str)
                 and isinstance(row.get('bylTtl'), str) and '대지안의공지' in _flat(row['bylTtl'])]


def parse_boundary_rows(text):
    """Read common-housing rows, preserving both boundary scopes and exceptions.

    Accept the two current MCP representations (HTML or Markdown tables).
    Unrecognized/duplicate/missing rows are failures rather than scalar defaults.
    The function does not choose an apartment subtype for '공동주택'.
    """
    if not isinstance(text, str) or not 40 <= len(text) <= MAX_ANNEX_TEXT:
        raise _fail('ANNEX_TEXT_FORMAT', '별표 텍스트의 길이·형식을 확인하지 못했습니다.')
    heads = list(re.finditer(r'(?m)^\s*([12])\s*\.\s*(건축선|인접\s*대지\s*경계선)[^\n]*', text))
    if len(heads) != 2 or [h[1] for h in heads] != ['1', '2'] or heads[0][2] != '건축선':
        raise _fail('ANNEX_BOUNDARY_SCOPES', '건축선·인접 대지경계선의 두 별표 구분을 확인하지 못했습니다.')
    output = []
    for index, head in enumerate(heads):
        scope = SCOPES[index]
        part = text[head.end():heads[index+1].start() if index+1 < len(heads) else len(text)]
        pairs = []
        if re.search(r'<table\b', part, re.I):
            root = Page(part).root
            for row in root.find('tr'):
                cells = [c.text() for c in row.children if hasattr(c, 'tag') and c.tag in ('td', 'th')]
                if len(cells) >= 2 and _housing_target(cells[0]):
                    pairs.append((' '.join(cells[:-1]), cells[-1]))
        else:
            for line in part.splitlines():
                if not line.lstrip().startswith('|'):
                    continue
                cells = [c.strip() for c in line.strip().strip('|').split('|')]
                if len(cells) >= 2 and _housing_target(cells[0]):
                    pairs.append((' '.join(cells[:-1]), _text(cells[-1])))
        if len(pairs) != 1:
            raise _fail('ANNEX_HOUSING_ROW_AMBIGUOUS', '별표의 공동주택 행이 누락되거나 중복돼 자동 추출하지 않습니다.')
        target, criteria = pairs[0]
        compact = _flat(criteria)
        matches = list(re.finditer(r'(아파트|연립주택|다세대주택)[:：]([0-9]+(?:\.[0-9]+)?)미터이상', compact))
        if len(matches) != 3 or {m[1] for m in matches} != {'아파트', '연립주택', '다세대주택'}:
            raise _fail('ANNEX_HOUSING_VALUES_INCOMPLETE', '공동주택 세부 용도별 거리·단위를 모두 확인하지 못했습니다.')
        urban = list(re.finditer(r'도시형생활주택\(아파트형\)(?:은|[:：])([0-9]+(?:\.[0-9]+)?)미터이상', compact))
        if '도시형생활주택' in compact and len(urban) != 1:
            raise _fail('ANNEX_URBAN_HOUSING_CONDITION', '도시형생활주택의 별도 거리 조건을 확인하지 못했습니다.')
        if len(target) > 4000 or len(criteria) > 8000:
            raise _fail('ANNEX_HOUSING_ROW_LIMIT', '공동주택 행이 일시 해석 한도를 넘었습니다.')
        # Keep the complete target qualifier (including commercial/fire-system
        # exceptions), never turn an exclusion into a zero-distance rule.
        conditions = [target]
        for match in matches:
            distance = float(match[2])
            if not 0 < distance <= 100:
                raise _fail('ANNEX_DISTANCE_RANGE', '별표 거리의 해석 범위를 확인하지 못했습니다.')
            row_conditions = list(conditions)
            if match[1] == '아파트' and urban:
                row_conditions.append('도시형생활주택(아파트형)에 해당하지 않는 아파트 행')
            output.append(dict(boundary_scope=scope, use=match[1], distance_m=distance,
                               conditions=row_conditions, excerpt=target+' | '+criteria,
                               applicability='UNKNOWN', calculation_enabled=False))
        if urban:
            distance = float(urban[0][1])
            if not 0 < distance <= 100:
                raise _fail('ANNEX_DISTANCE_RANGE', '별표 거리의 해석 범위를 확인하지 못했습니다.')
            output.append(dict(boundary_scope=scope, use='도시형생활주택(아파트형)',
                               distance_m=distance, conditions=conditions+['도시형생활주택(아파트형) 별도 행'],
                               excerpt=target+' | '+criteria, applicability='UNKNOWN', calculation_enabled=False))
    return output


def collect_boundary_annex(collector, source, *, planned_use=None):
    """Bind the original link and retrieve transient text candidates, bounded.

    Requires an already fetched municipal boundary provision. Only a fixed
    official origin and IDs observed on that exact version's list are queried.
    The caller should supply source['article']/['body'] from its original fetch.
    Errors are explicit receipts; they cannot mean 'no setback required'.
    """
    result = dict(format='MUNICIPAL_BOUNDARY_ANNEX_1', version=VERSION, status='NOT_COLLECTED',
                  source={k: source.get(k) for k in ('provider', 'record_id', 'title', 'reference',
                                                    'issued_on', 'effective_on', 'article') if source.get(k) is not None},
                  annex_number=None, annex_id=None, reference=None, rows=[],
                  planned_use=planned_use, selected_distance_m=None, collection_errors=[],
                  unresolved_reasons=[], retention='TRANSIENT_ONLY', persistable=False,
                  calculation_enabled=False, legal_status='UNKNOWN')
    if planned_use and _flat(planned_use) not in {'공동주택', '아파트', '연립주택', '다세대주택',
                                                  '연립', '다세대', '도시형생활주택(아파트형)'}:
        result.update(status='USE_NOT_SUPPORTED',
                      unresolved_reasons=['ANNEX_PARSER_COMMON_HOUSING_ONLY'])
        return result
    try:
        rid = source.get('record_id', '')
        title = source.get('title', '')
        body = source.get('body') or source.get('view_text') or ''
        if (source.get('provider') != 'ORDIN' or not isinstance(rid, str) or
                not re.fullmatch(r'[0-9]{1,12}', rid) or not isinstance(title, str) or
                not re.fullmatch(r'.{1,80}\s건축\s조례', title) or not isinstance(body, str) or
                '대지안의공지' not in _flat(body)):
            raise _fail('ANNEX_ORDINANCE_PROVISION_REQUIRED', '관할 건축 조례의 대지 안의 공지 원문 조항이 필요합니다.')
        refs = set(re.findall(r'별표\s*([0-9]{1,3}(?:\s*의\s*[0-9]{1,3})?)', body))
        if len(refs) != 1 or not next(iter(refs)).isdigit():
            raise _fail('ANNEX_REFERENCE_AMBIGUOUS', '원문 조항이 인용한 하나의 별표 번호를 확인하지 못했습니다.')
        number = str(int(next(iter(refs))))
        result['annex_number'] = number
        result['source'].setdefault('reference', ORIGIN+'ordinInfoP.do?'+urlencode({'ordinSeq':rid}))
        if not callable(getattr(collector, 'request', None)):
            raise _fail('ANNEX_OFFICIAL_COLLECTOR_UNAVAILABLE', '해당 조례 버전의 공식 별표 연결 조회기가 준비되지 않았습니다.')
        # Verify public metadata independently of a name-only MCP request.
        meta_raw = collector.request(ORIGIN+'ordinInfoP.do', {'ordinSeq':rid})
        meta = Page(meta_raw.decode('utf-8')).root
        if _hidden(meta, 'ordinSeq') != rid or _flat(_hidden(meta, 'ordinNm')) != _flat(title):
            raise _fail('ANNEX_ORDINANCE_IDENTITY', '공식 별표의 조례 ID·제명이 선택 원문과 다릅니다.')
        issued = re.sub(r'[^0-9]', '', source.get('issued_on') or '')
        if issued and _hidden(meta, 'ancYd') != issued:
            raise _fail('ANNEX_ORDINANCE_VERSION', '공식 별표의 조례 공포일이 선택 원문과 다릅니다.')
        if not issued:
            result['unresolved_reasons'].append('ORDINANCE_PUBLICATION_DATE_MISSING')
        list_raw, links = _annex_link(collector, rid, number)
        if len(links) != 1:
            raise _fail('ANNEX_ORIGINAL_LINK_MISSING', '해당 조례 버전의 대지 안의 공지 별표 원문 연결을 확인하지 못했습니다.')
        aid, label = links[0]
        result.update(annex_id=aid, title=label,
                      reference=ORIGIN+'ordinBylContentsInfoR.do?'+urlencode({'bylSeq':aid}),
                      viewer_reference=ORIGIN+'ordinBylInfoPLinkR.do?'+urlencode({'bylSeq':aid, 'ordinSeq':rid}),
                      metadata_sha256=hashlib.sha256(meta_raw).hexdigest(),
                      annex_list_sha256=hashlib.sha256(list_raw).hexdigest(),
                      original_link_status='EXACT_ORDINANCE_RECORD_LINKED')
        result['source'].update(ordinance_reference=result['source']['reference'],
                                reference=result['reference'], annex_id=aid, annex_number=number)
        info_raw = collector.request(ORIGIN+'ordinBylContentsInfoR.do', {'bylSeq':aid})
        info = Page(info_raw.decode('utf-8')).root
        file_id = _hidden(info, 'hanFlSeq')
        if file_id and re.fullmatch(r'[0-9]{1,12}', file_id) and int(file_id) > 0:
            result.update(original_file_id=file_id,
                          original_file_reference=ORIGIN+'flDownload.do?'+urlencode({'flSeq':file_id}),
                          original_file_format='HWP', original_file_status='LINKED_NOT_DOWNLOADED')
        result.update(status='ORIGINAL_ANNEX_LINKED', annex_metadata_sha256=hashlib.sha256(info_raw).hexdigest())
        result['unresolved_reasons'].extend(['MCP_ANNEX_VERSION_NOT_BOUND',
            'ANNEX_REFERENCE_DATE_AND_CHANGE_CHAIN_REVIEW_REQUIRED',
            'BOUNDARY_CLASSIFICATION_AND_SITE_PLAN_REVIEW_REQUIRED',
            'HOUSING_SUBTYPE_AND_ANNEX_EXCEPTIONS_REVIEW_REQUIRED'])
        mcp = getattr(collector, 'mcp', None)
        if mcp is None or not callable(getattr(mcp, 'call', None)):
            raise _fail('ANNEX_TEXT_EXTRACTOR_UNAVAILABLE', '별표 원문 연결은 확보했으나 일시 텍스트 추출기가 준비되지 않았습니다.')
        text = mcp.call('get_annexes', {'lawName':title, 'annexNo':number})
        # The service must identify the same title/number. This is deliberately
        # weaker than exact-version binding and is labelled as such above.
        opening = text.split('\n', 1)[0] if isinstance(text, str) else ''
        if not _flat(opening).startswith(_flat(title)+'-') or not re.search(r'\[별표\s*'+re.escape(number)+r'\]', text):
            raise _fail('ANNEX_EXTRACTED_IDENTITY', '추출한 별표의 조례 제명·번호를 확인하지 못했습니다.')
        rows = parse_boundary_rows(text)
        result.update(status='HOUSING_ROWS_IDENTIFIED_VERSION_REVIEW_REQUIRED', rows=rows,
                      text_sha256=hashlib.sha256(text.encode()).hexdigest(),
                      text_transport='KOREAN_LAW_MCP_NAME_ONLY',
                      text_version_binding='NOT_VERIFIED',
                      parser_coverage='COMMON_HOUSING_ROWS_ONLY')
    except (UnicodeError, ValueError):
        result['collection_errors'].append(dict(code='ANNEX_RESPONSE_FORMAT', message='공식 별표 응답 형식을 확인하지 못했습니다.'))
        result['unresolved_reasons'].append('ANNEX_COLLECTION_OR_PARSING_FAILED')
    except ProviderError as exc:
        result['collection_errors'].append(dict(code=exc.code, message=exc.message))
        result['unresolved_reasons'].append('ANNEX_COLLECTION_OR_PARSING_FAILED')
    result['unresolved_reasons'] = list(dict.fromkeys(result['unresolved_reasons']))
    result['source'].update({k:result[k] for k in ('metadata_sha256', 'annex_list_sha256',
        'annex_metadata_sha256', 'original_file_id', 'original_file_reference',
        'text_sha256', 'text_version_binding', 'text_transport') if k in result})
    result['source'].update(retention='TRANSIENT_ONLY')
    return result
