"""Fixed-origin official collectors. Responses stay in memory; no credential URLs leave here."""
import re
import hashlib
from datetime import date
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlencode, urlsplit
from xml.etree import ElementTree as ET
from threading import BoundedSemaphore

import httpx
from .provider_http import provider_client

from .vworld import ProviderError

_UPSTREAM_SLOTS = BoundedSemaphore(6)


class Node:
    def __init__(self, tag='', attrs=()):
        self.tag, self.attrs, self.children = tag, dict(attrs), []

    def find(self, tag=None, cls=None):
        for item in self.children:
            if isinstance(item, Node):
                if (tag is None or item.tag == tag) and (cls is None or cls in item.attrs.get('class', '').split()):
                    yield item
                yield from item.find(tag, cls)

    def text(self):
        if self.tag in {'script', 'style'}:
            return ''
        return re.sub(r'\s+', ' ', ' '.join(x.text() if isinstance(x, Node) else x for x in self.children)).replace('\x00', '').strip()


class Page(HTMLParser):
    def __init__(self, text):
        super().__init__(convert_charrefs=True)
        self.root = Node()
        self.stack = [self.root]
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        if len(self.stack) >= 150:
            raise invalid()
        n = Node(tag, attrs)
        self.stack[-1].children.append(n)
        if tag not in {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'wbr'}:
            self.stack.append(n)

    def handle_endtag(self, tag):
        for i in range(len(self.stack)-1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                break

    def handle_data(self, text):
        self.stack[-1].children.append(text)


def invalid():
    return ProviderError('LEGAL_INVALID_RESPONSE', '공식 자료의 응답 형식이 바뀌었거나 불완전합니다. 원문을 확인하세요.', 502)


def iso_date(value):
    value = re.sub(r'[^0-9]', '', value or '')
    try:
        return date.fromisoformat(f'{value[:4]}-{value[4:6]}-{value[6:8]}').isoformat() if len(value) == 8 else None
    except ValueError:
        return None


def public_url(provider, record_id):
    if provider == 'EUM_ZONE':
        from .parcel_laws import ZONE_ID
        if not ZONE_ID.fullmatch(record_id):
            raise invalid()
        region, code = record_id.split(':')
        return 'https://www.eum.go.kr/web/ar/lw/lwLawDet.jsp?' + urlencode({'authCd': region, 'ucode': code})
    if provider == 'EUM':
        return 'https://www.eum.go.kr/web/gs/gv/gvGosiDet.jsp?seq=' + record_id
    return 'https://www.law.go.kr/LSW/' + ('ordinInfoP.do?ordinSeq=' if provider == 'ORDIN' else 'lsInfoP.do?lsiSeq=') + record_id


def bibliography(provider, record_id, title, issued_on=None, effective_on=None, issuer=None):
    return dict(provider=provider, record_id=record_id, title=title[:500], reference=public_url(provider, record_id),
                issued_on=issued_on, effective_on=effective_on, issuer=issuer[:200] if issuer else None, acquired_on=date.today().isoformat())


def parse_notice_list(text, page):
    root = Page(text).root
    if not any(n.attrs.get('name') == 'zonenm' for n in root.find('input')):
        raise invalid()
    items = []
    for row in root.find('tr'):
        cells = list(row.find('td'))
        for link in row.find('a'):
            href = link.attrs.get('href', '')
            if urlsplit(href).path.split('/')[-1] != 'gvGosiDet.jsp':
                continue
            seq = parse_qs(urlsplit(href).query).get('seq', [''])[0]
            if not seq.isdigit() or len(cells) != 4 or not iso_date(cells[0].text()):
                raise invalid()
            title = link.attrs.get('title') or link.text()
            items.append(bibliography('EUM', seq, title, iso_date(cells[0].text()), issuer=cells[3].text()))
    empty_markers = {'검색된 데이터가 없습니다', '검색 결과가 없습니다', '조회된 자료가 없습니다', '검색결과가 없습니다', '데이터가 없습니다'}
    if not items and not any(n.text().rstrip('.') in empty_markers for n in root.find('td')):
        raise invalid()
    return {'items': items, 'page': page, 'has_more': len(items) == 10,
            'status': 'CANDIDATES' if items else 'NOT_FOUND', 'coverage': '검색어·지역에 따른 목록 일부. 사업범위 적용 또는 전체 이력 수집을 뜻하지 않음'}


def parse_notice(text, record_id):
    root = Page(text).root
    blocks = list(root.find(cls='gv_det'))
    if len(blocks) != 1:
        raise invalid()
    block = blocks[0]
    heads = list(block.find('thead'))
    if not heads or not list(heads[0].find('th')):
        raise invalid()
    title = list(heads[0].find('th'))[0].text()
    fields = {}
    for row in block.find('tr'):
        last = None
        for n in row.children:
            if isinstance(n, Node) and n.tag == 'th':
                last = n.text()
            elif isinstance(n, Node) and n.tag == 'td' and last:
                fields[last] = n.text()
                last = None
    if not title or not fields.get('고시번호') or not iso_date(fields.get('고시일')):
        raise invalid()
    bodies = list(block.find(cls='edit_view'))
    body = '\n'.join(n.text() for n in bodies).strip()
    attachments = [n.text()[:300] for group in block.find(cls='file_add') for n in group.find('a')]
    attachment_links = []
    for group in block.find(cls='file_add'):
        for link in group.find('a'):
            match = re.fullmatch(r"javascript:download\('/web/FileDownload\.do',\s*'([^'\r\n]+)'\);?", link.attrs.get('href', ''))
            if match and valid_notice_attachment_path(match[1], record_id):
                attachment_links.append(dict(label=link.text()[:300], path=match[1],
                                             attachment_index=len(attachment_links), format='PDF'))
    result = bibliography('EUM', record_id, title, iso_date(fields['고시일']), issuer=fields.get('담당기관'))
    result.update(notice_number=fields['고시번호'], project_name=fields.get('사업명'), body=body,
                  attachments=attachments, attachment_links=attachment_links, collection_status=('BODY_WITH_ATTACHMENT_LIST' if attachments else 'BODY_COLLECTED') if body else 'LIST_ONLY',
                  attachment_status='LISTED_NOT_FETCHED' if attachments else 'MISSING_OR_UNLISTED')
    return result


def valid_notice_attachment_path(path, record_id):
    """Accept only the official notice's own PDF path, never caller URLs or traversal."""
    return (isinstance(path, str) and isinstance(record_id, str) and record_id.isdigit()
            and bool(re.fullmatch(r'/[0-9]{4}/[0-9]{2}/[0-9]{2}/[0-9]+/' + re.escape(record_id)
                                 + r'/[^/\\\x00-\x1f]{1,300}\.pdf', path, re.I))
            and '..' not in path and '%' not in path and '?' not in path and '#' not in path)


def xml_root(content):
    # Reject DTD/entity and UTF-16/32 encodings before ElementTree can expand anything.
    if len(content) > 4_000_000 or b'\x00' in content or re.search(br'<!\s*(?:DOCTYPE|ENTITY)', content, re.I):
        raise invalid()
    try:
        return ET.fromstring(content)
    except ET.ParseError:
        raise invalid() from None


def element_text(element, *tags):
    for tag in tags:
        value = element.findtext('.//' + tag)
        if value and value.strip():
            return value.strip()
    return None


def parse_law_list(content, provider, page):
    root = xml_root(content)
    total = root.findtext('totalCnt')
    if total is None or not total.isdigit():
        raise invalid()
    items = []
    tag = 'law' if provider == 'LAW' else 'ordin'
    for node in root.findall(tag):
        rid = element_text(node, '법령일련번호', '자치법규일련번호')
        title = element_text(node, '법령명한글', '자치법규명')
        if not rid or not rid.isdigit() or not title:
            raise invalid()
        items.append(bibliography(provider, rid, title, iso_date(element_text(node, '공포일자')),
                                  iso_date(element_text(node, '시행일자')), element_text(node, '소관부처명', '지자체기관명')))
    if int(total) and not items and page == 1:
        raise invalid()
    return dict(items=items, page=page, total=int(total), has_more=page*20 < int(total),
                status='CANDIDATES' if items else 'NOT_FOUND', coverage='현행 목록 검색. 과거·장래 시행과 적용례는 별도 확인')


def parse_law(content, provider, record_id):
    root = xml_root(content)
    title = element_text(root, '법령명_한글', '법령명한글', '자치법규명')
    if not title:
        raise invalid()
    body_parts = []
    content_tags = {'조내용'} if provider == 'ORDIN' else {'조문내용'}
    body_complete = any(node.tag in content_tags and ''.join(node.itertext()).strip() for node in root.iter())
    allowed_tags = {'조제목', '조내용', '부칙내용', '별표제목'} if provider == 'ORDIN' else {'조문내용', '조문제목', '항내용', '호내용', '목내용', '부칙내용', '별표제목'}
    for node in root.iter():
        if node.tag in allowed_tags:
            text = ''.join(node.itertext()).strip()
            if text:
                body_parts.append(text)
    result = bibliography(provider, record_id, title, iso_date(element_text(root, '공포일자')),
                          iso_date(element_text(root, '시행일자')), element_text(root, '소관부처명', '지자체기관명'))
    result.update(body='\n'.join(body_parts), attachments=[], attachment_status='ANNEX_CONTENT_NOT_VERIFIED',
                  collection_status='BODY_COLLECTED' if body_complete else 'PARTIAL_BODY' if body_parts else 'METADATA_ONLY')
    return result


class OfficialSources:
    def __init__(self, oc='', transport=None, mcp=None):
        self.configured = bool(oc) or mcp is not None
        self.mcp=mcp
        self._oc, self._transport = oc, transport

    def request(self, url, params=None, *, read_timeout=15, form=None, headers=None):
        try:
            with _UPSTREAM_SLOTS, provider_client(timeout=httpx.Timeout(read_timeout, connect=5), follow_redirects=False, trust_env=False,
                              transport=self._transport) as client:
                with client.stream('POST' if form is not None else 'GET', url,
                                   params=params, data=form, headers=headers) as response:
                    if response.status_code != 200:
                        if url == 'https://www.law.go.kr/LSW/ordinBylListR.do':
                            raise ProviderError('ANNEX_LIST_HTTP', f'국가법령정보센터에서 이 조례 버전의 별표 목록을 받지 못했습니다 (HTTP {response.status_code}). 조례 본문의 별표/서식에서 원문을 확인하세요.', 502)
                        raise ProviderError('LEGAL_UPSTREAM', f'공식 자료 서버가 HTTP {response.status_code}로 응답해 자료를 받지 못했습니다.', 502)
                    chunks, size = [], 0
                    for part in response.iter_bytes():
                        size += len(part)
                        if size > 4_000_000:
                            raise invalid()
                        chunks.append(part)
                    return b''.join(chunks)
        except httpx.HTTPError:
            raise ProviderError('LEGAL_CONNECTION', '공식 자료 서버에 연결하지 못했습니다. 잠시 후 다시 시도하세요.', 502) from None

    def require_oc(self):
        if not self._oc:
            raise ProviderError('LAW_NOT_CONFIGURED', '국가법령정보 공동활용 인증값이 없습니다. LAW_API_OC 환경변수를 설정한 서버에서 사용할 수 있습니다.', 503)

    def search(self, provider, query, page=1, region=None):
        if provider == 'EUM':
            field = 'gosino' if re.fullmatch(r'(?:19|20)[0-9]{2}-[0-9]{1,6}', query) else 'zonenm'
            params = {field: query, 'pageNo': str(page)}
            if region:
                params.update(select2=region[:2]+'00000000', selSggCd=region+'00000')
            try:
                encoded = urlencode(params, encoding='euc-kr')
            except UnicodeEncodeError:
                raise ProviderError('LEGAL_QUERY_ENCODING', '이 고시 검색은 한글·영문·숫자 검색어를 지원합니다.', 422) from None
            raw = self.request('https://www.eum.go.kr/web/gs/gv/gvGosiList.jsp?' + encoded)
            return parse_notice_list(raw.decode('euc-kr', errors='replace'), page)
        if self.mcp is not None:return self.mcp.search(provider,query,page)
        self.require_oc()
        raw = self.request('https://www.law.go.kr/DRF/lawSearch.do', {'OC': self._oc, 'target': 'law' if provider == 'LAW' else 'ordin',
                           'type': 'XML', 'query': query, 'page': page, 'display': 20})
        return parse_law_list(raw, provider, page)

    def detail(self, provider, record_id):
        if provider == 'EUM_ZONE':
            from .parcel_laws import ZONE_ID, ZONE_CONTENT, parse_zone
            if not ZONE_ID.fullmatch(record_id):
                raise invalid()
            region, code = record_id.split(':')
            raw = self.request(ZONE_CONTENT, {'AREA_CODE': region, 'ucode': code, 'carGbn': 'all'})
            return parse_zone(raw.decode('euc-kr', errors='replace'), record_id)
        if provider == 'EUM':
            raw = self.request(public_url(provider, record_id))
            return parse_notice(raw.decode('euc-kr', errors='replace'), record_id)
        if self.mcp is not None:return self.mcp.detail(provider,record_id)
        self.require_oc()
        raw = self.request('https://www.law.go.kr/DRF/lawService.do', {'OC': self._oc, 'target': 'law' if provider == 'LAW' else 'ordin',
                           'type': 'XML', 'MST': record_id})
        return parse_law(raw, provider, record_id)

    def parcel_sheet(self, pnu):
        from .parcel_laws import SHEET, pnu_params, parse_sheet, sheet_url
        fields=pnu_params(pnu)
        try:
            raw=self.request(SHEET,fields,read_timeout=30)
            return parse_sheet(raw.decode('cp949',errors='replace'),pnu)
        except ProviderError as first:
            if first.code not in {'EUM_SHEET_EMPTY','LEGAL_CONNECTION'}:
                raise
        # The official search form posts to the same detail page. Retry only
        # transient reads and always validate the *whole* second sheet afresh.
        raw=self.request(SHEET,form=fields,headers={'Referer':sheet_url(pnu),'Cache-Control':'no-cache'},read_timeout=20)
        return parse_sheet(raw.decode('cp949',errors='replace'),pnu)

    def notice_attachment(self, record_id, attachment_index=0):
        """Re-read the official link and POST only EUM's fixed download form, in memory."""
        if not isinstance(record_id, str) or not re.fullmatch(r'[0-9]{1,12}', record_id):
            raise invalid()
        if type(attachment_index) is not int or not 0 <= attachment_index < 10:
            raise invalid()
        detail = self.detail('EUM', record_id)
        links = detail.get('attachment_links', [])
        if attachment_index >= len(links):
            raise ProviderError('PLAN_PDF_LINK_MISSING', '고시의 공식 PDF 연결을 확인하지 못했습니다.', 422)
        link = links[attachment_index]
        if not valid_notice_attachment_path(link.get('path'), record_id):
            raise invalid()
        content = urlencode(dict(file=link['path'], gosi='Y', seq=record_id), encoding='euc-kr')
        try:
            with _UPSTREAM_SLOTS, provider_client(timeout=httpx.Timeout(20, connect=5), follow_redirects=False,
                                              trust_env=False, transport=self._transport) as client:
                with client.stream('POST', 'https://www.eum.go.kr/web/FileDownload.do', content=content,
                                   headers={'Content-Type': 'application/x-www-form-urlencoded',
                                            'Referer': public_url('EUM', record_id)}) as response:
                    if response.status_code != 200:
                        raise ProviderError('PLAN_PDF_DOWNLOAD', '공식 고시 PDF를 내려받지 못했습니다.', 502)
                    chunks, size = [], 0
                    for part in response.iter_bytes():
                        size += len(part)
                        if size > 8_000_000:
                            raise ProviderError('PLAN_PDF_LIMIT', '공식 고시 PDF가 일시 열람 한도를 넘었습니다.', 422)
                        chunks.append(part)
            raw = b''.join(chunks)
            if not raw.startswith(b'%PDF-'):
                raise invalid()
            return dict(bytes=raw, sha256=hashlib.sha256(raw).hexdigest(), label=link['label'],
                        attachment_index=attachment_index, reference=public_url('EUM', record_id),
                        retention='TRANSIENT_ONLY')
        except httpx.HTTPError:
            raise ProviderError('PLAN_PDF_CONNECTION', '공식 고시 PDF 서버에 연결하지 못했습니다.', 502) from None
