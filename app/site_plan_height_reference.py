"""Read the reviewed municipal notice for a parcel when its ordinary notice search misses it."""
from datetime import date
from hashlib import sha256
from io import BytesIO
import re
from threading import BoundedSemaphore

import httpx


PNU = '1123010900103720000'
URL = 'https://event.seoul.go.kr/snews/data/CN_MST/seoulsibo_20210901171411_28686.pdf'
DIGEST = '1337e1f08c6016f77afdb5897e975afd5330d5e547ef0c22f80815d3c4cb9bad'
PAGE = 69   # Printed page 68, PDF page 69.
ISSUED = '2021-09-02'
_pdf_slots = BoundedSemaphore(2)
SOURCE = {'provider':'SEOUL_GAZETTE', 'record_id':'2021-484', 'notice_number':'서울특별시고시 제2021-484호',
          'title':'휘경2구역 재정비촉진계획 변경 결정', 'issued_on':ISSUED, 'reference':f'{URL}#page={PAGE}'}


def _download():
    with httpx.Client(timeout=httpx.Timeout(12, connect=4), follow_redirects=False, trust_env=False) as client:
        with client.stream('GET', URL) as reply:
            reply.raise_for_status()
            data = bytearray()
            for chunk in reply.iter_bytes():
                data.extend(chunk)
                if len(data) > 20_000_000:
                    raise ValueError('gazette size exceeds read limit')
            return data


def _page_text(data):
    if sha256(data).hexdigest() != DIGEST:
        raise ValueError('gazette bytes changed')
    from pypdf import PdfReader
    from pypdf.generic import DecodedStreamObject, NameObject

    page = PdfReader(BytesIO(data), strict=True).pages[PAGE-1]
    # This edition uses Adobe-Korea1 CIDs without a Unicode map. Restore its
    # ASCII and KS X 1001 precomposed Hangul ranges only on this in-memory page.
    pairs = {cid:chr(cid+31) for cid in range(1,96)}
    for index in range(2350):
        pairs[1086+index] = bytes((0xb0+index//94, 0xa1+index%94)).decode('euc_kr')
    cmap = DecodedStreamObject()
    mapping = '\n'.join(f'<{cid:04X}> <{ord(char):04X}>' for cid, char in pairs.items())
    cmap.set_data((f'begincmap\n1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n'
                   f'{len(pairs)} beginbfchar\n{mapping}\nendbfchar\nendcmap').encode('ascii'))
    for ref in page['/Resources']['/Font'].values():
        font = ref.get_object()
        child = font['/DescendantFonts'][0].get_object()
        if child['/CIDSystemInfo']['/Ordering'] == 'Korea1' and '/ToUnicode' not in font:
            font[NameObject('/ToUnicode')] = cmap
    return page.extract_text(extraction_mode='layout')


def _changed_row(text):
    lines = [' '.join(line.split()) for line in text.splitlines() if line.strip()]
    flat = '\n'.join(lines)
    rows = [i for i,line in enumerate(lines) if line.startswith('6-1 ')]
    if len(rows) != 2 or '건축시설계획 (변경)' not in flat or '평균 최고' not in flat[:flat.index('6-1 ')]:
        raise ValueError('table header or plot mismatch')
    first, changed = rows
    if '기정 ' not in '\n'.join(lines[first:changed]) or not any(
            line.startswith('변경 ') and '6-2 ' in line for line in lines[changed:changed+8]):
        raise ValueError('change group mismatch')
    plot = lines[changed]
    lot = lines[changed+1]
    if ('동대문구 휘경동' not in plot or not lot.startswith('372번지 ') or
            '공동주택' not in lot or not plot.endswith('이하 이하') or lines[changed+2] != '이하) 이하)'):
        raise ValueError('location/use/upper-bound cells mismatch')
    floors = re.fullmatch(r'(\d+)층 (\d+)층', lines[changed-1])
    metres = re.search(r'\(([0-9]+(?:\.\d+)?)m \(([0-9]+(?:\.\d+)?)m$', lot)
    if not floors or not metres:
        raise ValueError('maximum column unresolved')
    # The second cell in each pair is the 최고 column, following 평균.
    return float(metres[2]), int(floors[2])


def _plot_comparison(text):
    """Read both 6-1 rows from this hash-pinned gazette layout, independently."""
    lines = [' '.join(line.split()) for line in text.splitlines() if line.strip()]
    indices = [i for i,line in enumerate(lines) if line.startswith('6-1 ')]
    if len(indices) != 2:
        return None
    header = ' '.join(lines[:indices[0]-1])
    if not all(label in header for label in ('건축시설계획 (변경)', '연면적 용적률 높이', '건폐율(%)(%)', '평균 최고')):
        return None
    result = []
    for i in indices:
        floors = re.fullmatch(r'(\d+)층 (\d+)층', lines[i-1])
        cells = re.fullmatch(r'6-1 ([\d,]+(?:\.\d+)?) 동대문구 휘경동 (\d+(?:\.\d+)?) (\d+(?:\.\d+)?) 이하 이하', lines[i])
        use = re.fullmatch(r'372번지 (\d+(?:,\d{3})*(?:\.\d+)?) 공동주택 및부대복리시설이하 이하 \((\d+(?:\.\d+)?)m \((\d+(?:\.\d+)?)m', lines[i+1])
        if not (floors and cells and use and lines[i+2]=='이하) 이하)'):
            return None
        area, coverage, far = (float(value.replace(',','')) for value in cells.groups())
        if not (0 < area <= 1e8 and 0 <= coverage <= 100 and 0 <= far <= 10000):
            return None
        result.append(dict(plot_area_m2=area, coverage_percent=coverage, far_percent=far,
                           listed_gross_area_m2=float(use[1].replace(',','')),
                           average_height_m=float(use[2]), average_storeys=int(floors[1]),
                           height_limit_m=float(use[3]), storeys_limit=int(floors[2])))
    plan_lines=[]
    for index,line in enumerate(lines[:-1]):
        rail=re.fullmatch(r'건축물의 건축선에 [∙·] 중앙선 철로변\s*:\s*(\d+(?:\.\d+)?)m',line)
        road=re.fullmatch(r'관한 계획 [∙·] 기타 도로변\s*:\s*(\d+(?:\.\d+)?)m',lines[index+1])
        if rail and road:plan_lines.append((float(rail[1]),float(road[1])))
    edges=[]
    if len(plan_lines)==1 and all(0<=value<=1000 for value in plan_lines[0]):
        edges=[{'boundary_type':label,'distance_m':value} for label,value in zip(('중앙선 철로변','기타 도로변'),plan_lines[0])]
    return {'pnu':PNU,'plan_block':'6-1','issued_on':ISSUED,'page':PAGE,'document_sha256':DIGEST,
            'text_sha256':sha256(text.encode()).hexdigest(),'before':result[0],'after':result[1],
            'plan_building_lines':edges}


def _read_publication(fetch):
    try:
        from pypdf.errors import PdfReadError
    except ImportError:
        return None
    try:
        with _pdf_slots:
            text = _page_text((fetch or _download)())
        height, floors = _changed_row(text)
        return text, height, floors, _plot_comparison(text)
    except (httpx.HTTPError, ValueError, PdfReadError, KeyError, IndexError):
        return None


def document_example(failure, as_of, use, *, fetch=None):
    """The publication can be read independently when EUM returns an empty sheet."""
    if (failure.get('pnu') != PNU or failure.get('code') != 'EUM_SHEET_EMPTY'
            or as_of < date.fromisoformat(ISSUED) or use != '공동주택'):
        return None
    result = {'source':dict(SOURCE), 'page':PAGE, 'scope':'PUBLICATION_ONLY',
              'current_site_limit':None, 'layout_calculation_enabled':False}
    publication = _read_publication(fetch)
    if publication:
        from .height_budget import scenarios
        _, height, storeys, plot = publication
        result.update(values={'height_limit_m':height, 'storeys_limit':storeys},
                      calculation=scenarios(height, max(0, storeys-1)), document_sha256=DIGEST)
        if plot and plot['after']['height_limit_m']==height and plot['after']['storeys_limit']==storeys:
            result['publication_plot']=plot['after']
    return result


def collect_site_height_reference(sheet, as_of, *, fetch=None, on_fetch=None):
    if (sheet.get('pnu') != PNU or sheet.get('returned_pnu') != PNU or
            sheet.get('identity_status') != 'PNU_AND_VISIBLE_LOT_MATCHED' or
            not re.fullmatch(r'서울특별시\s+동대문구\s+휘경동\s+372(?:번지)?',sheet.get('location') or '') or
            not as_of or date.fromisoformat(str(as_of)) < date.fromisoformat(ISSUED)):
        return None
    result = {'status':'SOURCE_ONLY','source':dict(SOURCE),'numeric_candidates':[],
              'calculation_enabled':False,'applicability':'UNKNOWN','retention':'TRANSIENT_ONLY'}
    if on_fetch:
        on_fetch()
    publication = _read_publication(fetch)
    if not publication:
        return result
    text, height, floors, result['plot_comparison'] = publication
    for kind,value,unit,tier in [('height_m',height,'m','FACILITY_HEIGHT'),('max_floors',floors,'storeys','FACILITY_STOREYS')]:
        result['numeric_candidates'].append(dict(kind=kind,value=value,unit=unit,tier=tier,page=PAGE,
            clause='건축시설계획 변경 · 휘경동 372번지 공동주택 · 최고 열',scope='DATED_PARCEL_PLAN_ROW',
            plan_block='6-1',plan_name='휘경2재정비촉진구역',document_sha256=DIGEST,
            text_sha256=sha256(text.encode()).hexdigest(),source=dict(SOURCE),
            conditions=['기준일까지 변경 이력 및 해당 사업 적용 조건 확인 필요'],applicability='UNKNOWN',
            parcel_binding={'status':'EXACT_ADDRESS_ROW_MATCH','pnu':sheet['pnu'],
                'location':sheet['location'],'planned_use':'공동주택','row_state':'CHANGED',
                'row_key':'facility-changed-6-1','plan_block':'6-1','verified_by':'seoul-gazette-row-parser-1'},
            status='SOURCE_TEXT_CANDIDATE',retention='TRANSIENT_ONLY'))
    result['status'] = 'DATED_PARCEL_ROW_IDENTIFIED'
    return result
