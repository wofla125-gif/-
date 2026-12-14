"""PNU-bound Eum viewing sheets and source discovery. Provider content is transient."""
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal
from urllib.parse import urlencode

from .law_sources import Node, Page, bibliography, invalid
from .vworld import ProviderError

SHEET = 'https://www.eum.go.kr/web/ar/lu/luLandDet.jsp'
ZONE_CONTENT = 'https://www.eum.go.kr/web/ar/lw/lwLawDetContentsAjax.jsp'
# EUM also uses ZA + four digits for local landscape designations.
ZONE_CODE_PATTERN = r'(?:U[A-Z0-9]{5}|ZA[0-9]{4})'
ZONE_ID = re.compile(r'^[0-9]{5}:' + ZONE_CODE_PATTERN + r'$')
LINK = re.compile(r"^javascript:fn_lwLawDet\('([0-9]{5})','(" + ZONE_CODE_PATTERN + r")','([^'\r\n]{1,500})'\);?$")
GROUPS = [('present_mark1', 'NATIONAL_PLANNING_ACT'), ('present_mark2', 'OTHER_ACTS'), ('present_mark3', 'OTHER_NOTATIONS')]
MAX_ZONES = 30
MAX_NOTICE_QUERIES = 20


def pnu_params(pnu):
    if not re.fullmatch(r'[0-9]{10}[12][0-9]{8}', pnu) or int(pnu[11:15]) == 0:
        raise ProviderError('INVALID_PNU', '조회할 필지 PNU를 확인하세요.', 422)
    return dict(pnu=pnu, mode='search', selGbn='umd', selSido=pnu[:2], selSgg=pnu[2:5],
                selUmd=pnu[5:8], selRi=pnu[8:10], landGbn=pnu[10],
                bobn=str(int(pnu[11:15])), bubn=str(int(pnu[15:])), isNoScr='script')


def sheet_url(pnu):
    return SHEET + '?' + urlencode(pnu_params(pnu))


def zone_name(value):
    return re.split(r'[<(（]', value)[0].strip()


def comma_groups(value):
    """A notation may itself contain commas in its parenthesized qualifications."""
    level, start = 0, 0
    for i, char in enumerate(value):
        if char in '(（':
            level += 1
        elif char in ')）':
            level = max(0, level-1)
        elif char == ',' and level == 0:
            if value[start:i].strip():
                yield value[start:i].strip()
            start = i+1
    if value[start:].strip():
        yield value[start:].strip()


def parse_sheet(text, pnu):
    pnu_params(pnu)
    root = Page(text).root
    ids = [n.attrs.get('value') for n in root.find('input') if n.attrs.get('id') == 'pnu']
    if ids != [pnu]:
        raise ProviderError('EUM_PARCEL_MISMATCH', '토지이음 응답의 필지가 선택 필지와 다릅니다. 이 자료는 사용하지 않습니다.', 502)
    # An echoed hidden PNU alone is insufficient: require visible location/lot and actual table data.
    tables = [n for n in root.find('table') if any('소재지, 지목, 면적' in c.text() for c in n.find('caption'))]
    if len(tables) != 1:
        raise invalid()
    location = None
    for row in tables[0].find('tr'):
        cells = [n for n in row.children if isinstance(n, Node) and n.tag in {'th', 'td'}]
        if len(cells) == 2 and cells[0].text() == '소재지':
            location = cells[1].text()
    lot = ('산' if pnu[10] == '2' else '') + str(int(pnu[11:15])) + ('-'+str(int(pnu[15:])) if int(pnu[15:]) else '')
    if location == '':
        raise ProviderError('EUM_SHEET_EMPTY', '토지이음이 반환한 갑지에서 소재지를 읽지 못했습니다. 잠시 후 법규 다시 조회를 눌러 주세요.', 502)
    if not location or not re.search(r'\s' + re.escape(lot).replace('산', r'산\s*') + r'(?:번지)?\s*$', location):
        raise ProviderError('EUM_PARCEL_MISMATCH', '토지이음 소재지·지번을 선택 필지와 대조하지 못했습니다. 이 자료는 사용하지 않습니다.', 502)
    area_nodes = [n for n in tables[0].find('td') if n.attrs.get('id') == 'present_area']
    if len(area_nodes)==1 and area_nodes[0].text() in {'','㎡','-'}:
        raise ProviderError('EUM_SHEET_EMPTY', '토지이음이 반환한 갑지에서 면적을 읽지 못했습니다. 잠시 후 법규 다시 조회를 눌러 주세요.', 502)
    area = area_nodes[0].text().replace(',', '') if len(area_nodes) == 1 else ''
    m = re.fullmatch(r'([0-9]+(?:\.[0-9]+)?)\s*㎡', area)
    if not m or Decimal(m[1]) <= 0:
        raise invalid()
    classes = [n.attrs.get('value') for n in tables[0].find('input') if n.attrs.get('name') == 'present_class_val']
    designations, incomplete_groups = [], []
    for cell_id, group in GROUPS:
        cells = [n for n in root.find('td') if n.attrs.get('id') == cell_id]
        if len(cells) != 1:
            raise invalid()
        cell = cells[0]
        if not cell.text():
            incomplete_groups.append(group)
        found = set()
        for link in cell.find('a'):
            match = LINK.fullmatch(link.attrs.get('href', ''))
            if not match:
                if 'fn_lwLawDet' in link.attrs.get('href', '') or link.text() == '자세히':
                    raise invalid()
                continue
            region, code, label = match.groups()
            if region != pnu[:5]:
                raise ProviderError('EUM_PARCEL_MISMATCH', '필지와 다른 관할의 지역지구 응답을 사용하지 않습니다.', 502)
            if code not in found:
                designations.append(dict(code=code, name=label, group=group, region=region))
                found.add(code)
        expected = {n.attrs.get('value') for n in cell.find('input') if n.attrs.get('name') == 'mark_ucode'}
        for n in cell.find():
            marker = re.fullmatch(r'live_layer_(' + ZONE_CODE_PATTERN + r')_[0-9]+', n.attrs.get('id', ''))
            if marker:
                expected.add(marker[1])
        if not expected.issubset(found):
            raise invalid()
        if group == 'OTHER_NOTATIONS':
            for label in comma_groups(cell.text()):
                if label not in {'-', '해당없음', '해당 없음', '없음'}:
                    designations.append(dict(code=None, name=label[:1000], group=group, region=pnu[:5]))
        elif cell.text() and not found and cell.text() not in {'-', '해당없음', '해당 없음', '없음'}:
            raise invalid()  # An altered DOM must never become an empty successful designation list.
    if len(designations) > 100:
        raise invalid()
    return dict(provider='EUM', pnu=pnu, returned_pnu=ids[0], location=location, land_category=classes[0] if len(classes) == 1 else None,
                viewed_area_m2=m[1], area_status='VIEWED_NOT_SURVEYED', designations=designations,
                reference=sheet_url(pnu), acquired_at=datetime.now(timezone.utc).isoformat(), status='SHEET_PARTIAL' if incomplete_groups else 'SHEET_COLLECTED',
                incomplete_groups=incomplete_groups,
                identity_status='PNU_AND_VISIBLE_LOT_MATCHED', retention='TRANSIENT_ONLY',
                legal_status='UNKNOWN', certificate_issued=False,
                limitations=['토지이용계획 열람자료이며 발급된 토지이용계획확인서가 아님',
                             '기준일의 이력·실제 사업경계·지구별 저촉 면적·인허가 적용성은 별도 검토'])


def parse_zone(text, record_id):
    if not ZONE_ID.fullmatch(record_id):
        raise invalid()
    root = Page(text).root
    blocks = [n for n in root.find() if n.attrs.get('id') == 'ArServiceManage']
    if len(blocks) != 1:
        raise invalid()
    block = blocks[0]
    heads = list(block.find('strong', 'font_red'))
    titles = list(block.find('span', 'SPAN_JO_TITLE'))
    contents = [n for n in block.find() if n.attrs.get('id') == 'ArService_law']
    if len(heads) != 1 or not heads[0].text() or not titles or not contents or not any(n.text() for n in contents):
        raise invalid()
    result = bibliography('EUM_ZONE', record_id, heads[0].text() + ' · 지역지구별 규제법령집', issuer='토지이음')
    result.update(zone_name=heads[0].text(), body='\n'.join(n.text() for n in contents),
                  article_titles=list(dict.fromkeys(n.text() for n in titles)), article_count=len(titles), attachments=[],
                  collection_status='EUM_PROVISIONS_COLLECTED', attachment_status='ANNEX_CONTENT_NOT_VERIFIED',
                  original_law_status='MOLEG_ORIGINAL_NOT_FETCHED', jurisdiction_status='REQUESTED_REGION_NOT_INDEPENDENTLY_VERIFIED')
    from .evidence_hierarchy import sections
    result['law_sections']=sections(block,result['reference'])
    result['law_sections_coverage']={'body_blocks':len(contents),'attributed_blocks':len(result['law_sections']),
                                     'unattributed_blocks':max(0,len(contents)-len(result['law_sections'])),
                                     'display_truncated_blocks':sum(s['truncated'] for s in result['law_sections'])}
    return result


def notice_queries(sheet):
    from .evidence_hierarchy import DISTRICT,PLAN_DESIGNATION
    result = []
    # Trace district-plan documents first, retaining the original query too.
    zones=sorted(sheet['designations'],key=lambda z:0 if DISTRICT.search(z['name']) else 1 if PLAN_DESIGNATION.search(z['name']) else 2)
    for zone in zones:
        term = zone_name(zone['name'])
        if PLAN_DESIGNATION.search(zone['name']):
            for named in re.findall(r'[（(]([^()（）]{2,70})[）)]',zone['name']):
                if len(re.findall(r'[가-힣]',named))<2 or re.search(r'고시|\d{4}|미수립|해제',named):continue
                query=named.strip() if DISTRICT.search(named) else named.strip()+(' 지구단위계획' if DISTRICT.search(zone['name']) else ' 지구계획')
                if query not in [x['query'] for x in result]:result.append(dict(query=query,designation_codes=[zone['code']]))
        if DISTRICT.search(zone['name']) and not any(x['query']=='지구단위계획' for x in result):
            result.append(dict(query='지구단위계획',designation_codes=[z['code'] for z in zones if DISTRICT.search(z['name'])]))
        if len(term) >= 2 and term not in [x['query'] for x in result]:
            result.append(dict(query=term, designation_codes=[z['code'] for z in sheet['designations'] if zone_name(z['name']) == term]))
    return result


def association(sheet, code, method, query=None):
    return dict(pnu=sheet['pnu'], sheet_reference=sheet['reference'], acquired_at=sheet['acquired_at'],
                designation_code=code, method=method, query=query, spatial_status='UNVERIFIED')


def mcp_titles(rows):
    """Only names actually attributed by the Eum DOM, never generated query text."""
    from .evidence_hierarchy import authority
    titles={}
    for row in rows:
        for source in row['sources']:
            for section in source.get('law_sections',[]):
                title=section['law_title'].strip()
                kind=authority(title)
                provider='ORDIN' if kind in ('LOCAL_ORDINANCE','LOCAL_RULE') else 'LAW' if kind in ('ACT','PRESIDENTIAL_DECREE','MINISTERIAL_RULE') else None
                if provider and 2<=len(title)<=150:
                    titles.setdefault((provider,title),set()).add(row['code'])
    def rank(item):
        title=re.sub(r'\s+','',item[1])
        # Collection order only, never a choice of controlling legal authority.
        core=any(term in title for term in ('건축','도시계획','국토의계획','주택','주차'))
        return (0 if core else 1,0 if item[0]=='ORDIN' else 1,item[1])
    return sorted([(provider,title,sorted(codes)) for (provider,title),codes in titles.items()],key=rank)


def mcp_articles(rows,title):
    found={}
    important={'coverage_pct','far_pct','height','storeys','open_space','daylight','sunlight','north_sunlight','separation'}
    for row in rows:
        for source in row['sources']:
            for section in source.get('law_sections',[]):
                if section['law_title'].strip()!=title:continue
                match=re.search(r'제\s*(\d{1,4})\s*조(?:\s*의\s*(\d{1,3}))?',section.get('article_title',''))
                if not match:continue
                article='제'+match[1]+'조'+('의'+match[2] if match[2] else '')
                priority=0 if important.intersection(section.get('topics',[])) else 1
                found[article]=min(priority,found.get(article,priority))
    return sorted(found,key=lambda a:(found[a],int(re.search(r'\d+',a)[0]),a))


def collect_mcp_references(collector,sheet,rows):
    from .regulations import source_review,LegalContext
    titles=mcp_titles(rows)
    def one(item):
        provider,title,codes=item
        try:
            listing=collector.search(provider,title)
            exact=[s for s in listing['items'] if re.sub(r'\s+','',s['title'])==re.sub(r'\s+','',title)]
            if len(exact)!=1:
                return dict(designation=title,status='FETCH_FAILED',sources=[],error_code='LAW_TITLE_AMBIGUOUS',error_message='정확한 명칭의 단일 원문을 특정하지 못했습니다. 다른 조례를 대신 선택하지 않습니다.')
            articles=mcp_articles(rows,title)
            parts=[collector.mcp.detail(provider,exact[0]['record_id'],article) for article in articles[:3]]
            if not parts:parts=[collector.detail(provider,exact[0]['record_id'])]
            if any(re.sub(r'\s+','',part['title'])!=re.sub(r'\s+','',title) for part in parts):raise invalid()
            detail=dict(parts[0])
            detail.update(body='\n\n'.join(p['body'] for p in parts),view_text='\n\n'.join(p['view_text'] for p in parts),
                          requested_articles=articles[:3],omitted_article_count=max(0,len(articles)-3),
                          collection_scope='EUM_LINKED_ARTICLES_ONLY' if articles else 'MCP_METADATA_ONLY',
                          article=None)
            if re.sub(r'\s+','',detail['title'])!=re.sub(r'\s+','',title):raise invalid()
            reviewed=source_review(detail,LegalContext())
            reviewed['parcel_evidence']=[association(sheet,code,'MCP_MATCHED_EUM_LAW_TITLE',title) for code in codes]
            return dict(designation=title,status='COLLECTED',sources=[reviewed])
        except ProviderError as exc:
            return dict(designation=title,status='FETCH_FAILED',sources=[],error_code=exc.code,error_message=exc.message)
    with ThreadPoolExecutor(max_workers=2) as pool:result=list(pool.map(one,titles[:4]))
    return result,max(0,len(titles)-4)


def collect_materials(collector, sheet, kind, *, include_mcp=True):
    """Bounded work, local failures and honest first-page coverage; no persistent response cache."""
    from .regulations import source_review, LegalContext
    if kind == 'regulations':
        jobs = [z for z in sheet['designations'] if z['code']]
        jobs = list({z['code']: z for z in jobs}.values())
    else:
        jobs = notice_queries(sheet)
    limit = MAX_ZONES if kind == 'regulations' else MAX_NOTICE_QUERIES

    def one(job):
        try:
            if kind == 'regulations':
                detail = collector.detail('EUM_ZONE', sheet['pnu'][:5] + ':' + job['code'])
                if zone_name(detail['zone_name']) != zone_name(job['name']):
                    raise invalid()
                detail = source_review(detail, LegalContext())
                detail['parcel_evidence'] = [association(sheet, job['code'], 'DIRECT_DESIGNATION_LINK')]
                return dict(designation=job['name'], code=job['code'], status='COLLECTED', sources=[detail])
            listing = collector.search('EUM', job['query'], 1, sheet['pnu'][:5])
            sources = []
            for item in listing['items']:
                detail = dict(item, collection_status='LISTED_NOT_FETCHED')
                detail['parcel_evidence'] = [association(sheet, code, 'DESIGNATION_REGION_SEARCH', job['query']) for code in job['designation_codes']]
                sources.append(detail)
            return dict(designation=job['query'], query=job['query'], status=listing['status'], sources=sources,
                        page=1, has_more=listing['has_more'], coverage='지정사항·시군구로 찾은 첫 페이지 후보. 필지 적용·전체 변경 이력 미검증')
        except ProviderError as exc:
            return dict(designation=job.get('name', job.get('query')), status='FETCH_FAILED', sources=[], error_code=exc.code, error_message=exc.message)

    with ThreadPoolExecutor(max_workers=3) as pool:
        rows = list(pool.map(one, jobs[:limit]))
    uncollected = 0
    mcp_unqueried=0
    if kind=='regulations' and include_mcp and getattr(collector,'mcp',None) is not None:
        extra,mcp_unqueried=collect_mcp_references(collector,sheet,rows)
        rows.extend(extra)
    if kind == 'notices':
        # Dedupe within this request only. Do not repeatedly download the same notice for several designations.
        unique = {s['record_id']: s for row in rows for s in row['sources']}
        from .evidence_hierarchy import priority
        ids = sorted(unique,key=lambda rid:priority(unique[rid]))[:20]
        uncollected = max(0, len(unique)-len(ids))

        def detail_one(record_id):
            try:
                return record_id, source_review(collector.detail('EUM', record_id), LegalContext())
            except ProviderError as exc:
                return record_id, dict(unique[record_id], collection_status='FETCH_FAILED', error_code=exc.code, error_message=exc.message)

        with ThreadPoolExecutor(max_workers=3) as pool:
            fetched = dict(pool.map(detail_one, ids))
        for row in rows:
            row['sources'] = [dict(fetched[s['record_id']], parcel_evidence=s['parcel_evidence']) if s['record_id'] in fetched else s for s in row['sources']]
    from .evidence_hierarchy import role,priority,describe
    for row in rows:
        for source in row['sources']:source['planning_role']=role(source)
        row['sources'].sort(key=priority)
    return dict(pnu=sheet['pnu'], sheet_acquired_at=sheet['acquired_at'], kind=kind, groups=rows,
                evidence_hierarchy=describe(sheet,[s for r in rows for s in r['sources']]),
                status='PARTIAL' if sheet.get('incomplete_groups') or len(jobs) > limit or uncollected or mcp_unqueried or any(r.get('has_more') or r['status'] == 'FETCH_FAILED' or any(s['collection_status'] in ('FETCH_FAILED','PARTIAL_BODY') for s in r['sources']) for r in rows) else 'COLLECTED',
                mcp_unqueried_law_count=mcp_unqueried,
                unqueried_count=max(0, len(jobs)-limit), uncollected_notice_count=uncollected, retention='TRANSIENT_ONLY', legal_status='UNKNOWN',
                coverage='지역지구별 규제법령 조문과 고시 검색 후보의 수집. 발급 확인서·국가법령정보 원문·첨부도면·전체 이력의 검수는 별개')


def verify_associations(collector, choice, selected_ids, sheets, searches):
    """Re-derive provenance on the server; never persist a browser's claim of parcel applicability."""
    evidence = []
    for pnu in choice.parcel_ids:
        if pnu not in selected_ids:
            raise ProviderError('LEGAL_PARCEL_SCOPE', '근거에 연결한 필지가 저장된 선택 범위에 없습니다.', 422)
        if pnu not in sheets:
            sheets[pnu] = collector.parcel_sheet(pnu)
        sheet = sheets[pnu]
        if choice.provider == 'EUM_ZONE':
            region, code = choice.record_id.split(':')
            if region != pnu[:5] or not any(z['code'] == code for z in sheet['designations']):
                raise ProviderError('LEGAL_PARCEL_SOURCE', '현재 갑지에 연결되지 않은 지역지구 근거입니다.', 422)
            evidence.append(association(sheet, code, 'DIRECT_DESIGNATION_LINK'))
        elif choice.provider == 'EUM':
            matched = False
            for job in notice_queries(sheet)[:MAX_NOTICE_QUERIES]:
                k = (pnu[:5], job['query'])
                if k not in searches:
                    searches[k] = collector.search('EUM', job['query'], 1, pnu[:5])
                if any(s['record_id'] == choice.record_id for s in searches[k]['items']):
                    evidence.extend(association(sheet, code, 'DESIGNATION_REGION_SEARCH', job['query']) for code in job['designation_codes'])
                    matched = True
                    break
            if not matched:
                raise ProviderError('LEGAL_PARCEL_SOURCE', '갑지 지정사항에서 이 고시 후보를 다시 확인하지 못했습니다. 다시 조회하세요.', 422)
        elif choice.provider in ('LAW','ORDIN') and getattr(collector,'mcp',None) is not None:
            key=('mcp_titles',pnu)
            if key not in searches:
                collected=[]
                for zone in sheet['designations'][:MAX_ZONES]:
                    if not zone.get('code'):continue
                    try:detail=collector.detail('EUM_ZONE',pnu[:5]+':'+zone['code'])
                    except ProviderError:continue  # Only successfully re-fetched attribution can prove this link.
                    if zone_name(detail['zone_name'])!=zone_name(zone['name']):raise invalid()
                    collected.append({'code':zone['code'],'sources':[detail]})
                searches[key]=mcp_titles(collected)
            found=False
            for provider,title,codes in searches[key][:4]:
                if provider!=choice.provider:continue
                lookup=('mcp_search',provider,title)
                if lookup not in searches:searches[lookup]=collector.search(provider,title)
                exact=[s for s in searches[lookup]['items'] if re.sub(r'\s+','',s['title'])==re.sub(r'\s+','',title)]
                if len(exact)==1 and exact[0]['record_id']==choice.record_id:
                    evidence.extend(association(sheet,code,'MCP_MATCHED_EUM_LAW_TITLE',title) for code in codes);found=True
            if not found:raise ProviderError('LEGAL_PARCEL_SOURCE','갑지의 행위제한 법령명에서 이 MCP 원문을 다시 연결하지 못했습니다.',422)
        else:
            raise ProviderError('LEGAL_PARCEL_SOURCE', '이 제공처의 필지 연계는 아직 검증되지 않았습니다.', 422)
    return evidence
