"""Bounded, read-only HTTP MCP adapter. No model, raw page or parcel is transmitted.

Remote implementation is contract-checked; no remote source is bundled or executed locally.
Only public law names/record IDs/articles are sent. LAW_API_OC is never forwarded.
"""
import json
import re
from threading import BoundedSemaphore, local

import httpx
from .provider_http import provider_client

from .vworld import ProviderError

ENDPOINT='https://mcp.gomdori.app/law'
EXPECTED_VERSION='4.15.21'
PROTOCOL='2024-11-05'
MAX_BYTES=4_000_000
SLOTS=BoundedSemaphore(3)
COMPATIBILITY_POLICY='same-minor-readonly-contract-1'
TOOL_FIELDS={'search_law':{'query':'string','display':'number'},
             'get_law_text':{'mst':'string','jo':'string'},
             'get_annexes':{'lawName':'string','annexNo':'string'},
             'execute_tool':{'tool_name':'string','params':'object'}}

def compatible_patch(version):
    match=re.fullmatch(r'4\.15\.(\d+)',version or '')
    return bool(match and int(match[1])>=21)

def verify_tool_contract(catalog,name,arguments):
    rows=[t for t in catalog.get('tools',[]) if isinstance(t,dict) and t.get('name')==name]
    if len(rows)!=1:raise error('LAW_MCP_CONTRACT','법령 MCP 필수 조회 도구를 확인하지 못했습니다.',503)
    row=rows[0];schema=row.get('inputSchema',{});props=schema.get('properties',{});annotations=row.get('annotations',{})
    if schema.get('type')!='object' or annotations.get('readOnlyHint') is not True or annotations.get('destructiveHint') is not False:
        raise error('LAW_MCP_CONTRACT','법령 MCP 읽기 전용 조회 계약이 변경됐습니다.',503)
    if not set(schema.get('required',[])).issubset(arguments) or any(props.get(k,{}).get('type')!=kind for k,kind in TOOL_FIELDS[name].items()):
        raise error('LAW_MCP_CONTRACT','법령 MCP 입력 계약이 변경됐습니다.',503)
    if any(k not in props for k in arguments):raise error('LAW_MCP_CONTRACT','법령 MCP 요청 항목을 지원하지 않습니다.',503)


def error(code='LAW_MCP_RESPONSE',message='법령 MCP 응답을 확인하지 못했습니다. 조회 실패는 규정 없음이 아닙니다.',status=502):
    return ProviderError(code,message,status)


def decode(payload,request_id):
    try:
        packets=[json.loads(payload)]
    except (ValueError,TypeError):
        try:packets=[json.loads('\n'.join(line[5:].lstrip() for line in event.splitlines() if line.startswith('data:'))) for event in re.split(r'\r?\n\r?\n',payload) if any(line.startswith('data:') for line in event.splitlines())]
        except ValueError:raise error() from None
    matches=[p for p in packets if isinstance(p,dict) and p.get('id')==request_id and p.get('jsonrpc')=='2.0']
    if len(matches)!=1 or 'error' in matches[0] or not isinstance(matches[0].get('result'),dict):raise error()
    return matches[0]['result']


def require_article_body(text,article,allow_plain_heading=False):
    """A citation, echoed error or TOC entry is not the requested provision."""
    if re.search(r'조문을\s*찾을\s*수\s*없|\bNOT_FOUND\b|^[ \t]*(?:#{1,6}[ \t]*)?(?:조문[ \t]*)?목차(?:[ \t]*[(:：]|[ \t]*$)',text,re.M|re.I):
        raise error('LAW_MCP_ARTICLE_MISSING','요청한 조문 본문 대신 미발견 안내·목차가 반환됐습니다.')
    # Ordinances carry the numbered heading in their body. National law also
    # uses a plain heading line when its upstream body omits the duplicate heading.
    heading=re.search(r'^\s*'+re.escape(article)+r'\([^()\r\n]{1,200}\)',text,re.M)
    if not heading and allow_plain_heading:
        heading=re.search(r'^[ \t]*'+re.escape(article)+r'[ \t]+[^\n]{1,200}\n',text,re.M)
    if not heading:raise error('LAW_MCP_ARTICLE_MISSING','요청한 조문의 본문 제목을 확인하지 못했습니다.')
    body=text[heading.end():].strip()
    body=re.split(r'(?:^|\n)\s*제\d+조(?:의\d+)?(?:\(|\s)',body,maxsplit=1)[0].strip()
    if len(body)<8 or not re.search(r'[가-힣]',body) or body.startswith(('목차','부칙','---','[TOC]')):
        raise error('LAW_MCP_ARTICLE_MISSING','요청한 조문 제목에 연결된 본문을 확인하지 못했습니다.')


class KoreanLawMCP:
    def __init__(self,transport=None,api_key=''):
        self.transport=transport;self.api_key=api_key;self._observed=local()

    def call(self,name,arguments):
        permitted={'search_law','get_law_text','execute_tool','get_annexes'}
        if name not in permitted or name=='execute_tool' and arguments.get('tool_name') not in {'search_ordinance','get_ordinance'}:
            raise error('LAW_MCP_TOOL','허용된 읽기 전용 법령 조회만 사용할 수 있습니다.',422)
        headers={'Accept':'application/json, text/event-stream','Content-Type':'application/json'}
        if self.api_key:headers['apikey']=self.api_key
        try:
            with SLOTS,provider_client(timeout=httpx.Timeout(35,connect=8),follow_redirects=False,trust_env=False,transport=self.transport) as client:
                def post(body):
                    with client.stream('POST',ENDPOINT,headers=headers,json=body) as response:
                        if response.status_code==429:raise error('LAW_MCP_RATE_LIMIT','법령 MCP 공용 조회 한도에 도달했습니다. 잠시 후 재조회하세요.',503)
                        if response.status_code not in (200,202,204):raise error('LAW_MCP_UPSTREAM','법령 MCP 연결이 거절되거나 중단됐습니다.',502)
                        chunks=[];size=0
                        for part in response.iter_bytes():
                            size+=len(part)
                            if size>MAX_BYTES:raise error('LAW_MCP_SIZE','법령 응답이 너무 큽니다. 특정 조문으로 조회하세요.')
                            chunks.append(part)
                        sid=response.headers.get('mcp-session-id')
                        if sid:
                            if len(sid)>512 or re.search(r'[\r\n]',sid):raise error()
                            headers['Mcp-Session-Id']=sid
                        return b''.join(chunks).decode('utf-8')
                init=decode(post({'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':PROTOCOL,'capabilities':{},'clientInfo':{'name':'site-layout-law-reader','version':'1'}}}),1)
                if init.get('serverInfo',{}).get('name')!='korean-law' or not compatible_patch(init.get('serverInfo',{}).get('version')):
                    raise error('LAW_MCP_VERSION','법령 MCP 서버 버전이 검증한 버전과 달라 어댑터 재검수가 필요합니다.',503)
                if init.get('protocolVersion')!=PROTOCOL:raise error('LAW_MCP_PROTOCOL','법령 MCP 통신 버전 재검수가 필요합니다.',503)
                headers['MCP-Protocol-Version']=PROTOCOL
                post({'jsonrpc':'2.0','method':'notifications/initialized'})
                version=init['serverInfo']['version']
                if version!=EXPECTED_VERSION:
                    catalog=decode(post({'jsonrpc':'2.0','id':3,'method':'tools/list'}),3)
                    verify_tool_contract(catalog,name,arguments)
                self._observed.version=version
                result=decode(post({'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':name,'arguments':arguments}}),2)
                if result.get('isError'):raise error('LAW_MCP_TOOL_ERROR','법령 MCP가 조회 오류를 반환했습니다. 원문·조회 조건을 확인하세요.')
                blocks=result.get('content')
                if not isinstance(blocks,list) or not blocks or any(not isinstance(b,dict) or b.get('type')!='text' or not isinstance(b.get('text'),str) for b in blocks):raise error()
                text='\n'.join(b['text'] for b in blocks)
                if re.search(r'\[(?:API_ERROR|EXTERNAL_API_ERROR|RATE_LIMIT|TIMEOUT)\]',text):raise error('LAW_MCP_TOOL_ERROR')
                return text
        except (httpx.HTTPError,UnicodeError):
            raise error('LAW_MCP_CONNECTION','법령 MCP에 연결하지 못했습니다. 잠시 후 다시 조회하세요.') from None

    def search(self,provider,query,page=1):
        from .law_sources import bibliography,iso_date
        if provider not in {'LAW','ORDIN'} or not 2<=len(query)<=150 or not 1<=page<=100:raise error('INVALID_INPUT',status=422)
        if provider=='ORDIN':
            if page != 1:
                raise error('LAW_MCP_PAGE','조례 MCP는 첫 100건을 제공합니다. 조례명을 구체화하세요.',422)
            text=self.call('execute_tool',{'tool_name':'search_ordinance','params':{'query':query,'display':100}})
            head=re.search(r'자치법규 검색 결과 \(총\s*(\d+)건,\s*(\d+)페이지\)',text)
            if not head or int(head[2])!=page:raise error()
            pattern=r'^\[(\d{1,12})\]\s+([^\n]+)\n(.*?)(?=^\[\d+\]|^💡|\Z)'
            items=[]
            for rid,title,body in re.findall(pattern,text,re.M|re.S):
                get=lambda k: (re.search(r'^\s*'+k+r':\s*([^\n]+)',body,re.M)[1] if re.search(r'^\s*'+k+r':\s*([^\n]+)',body,re.M) else None)
                items.append(bibliography(provider,rid,title.strip(),iso_date(get('공포일')),iso_date(get('시행일')),get('지자체')))
            total=int(head[1]);more=False
        else:
            if page!=1:raise error('LAW_MCP_PAGE','법령 MCP 검색은 첫 목록을 제공합니다. 법령명을 구체화하세요.',422)
            text=self.call('search_law',{'query':query,'display':50})
            if text.startswith('[FALLBACK]'):raise error('LAW_MCP_SOURCE_KIND','법령 검색 결과가 자치법규로 전환됐습니다. 조례 제공처를 선택하세요.',422)
            head=re.search(r'검색 결과 \(총\s*(\d+)건',text)
            if not head:
                if re.search(r'검색 결과가 없습니다|검색 결과 \(총 0건',text):total=0;items=[]
                else:raise error()
            else:
                total=int(head[1]);items=[]
                for title,body in re.findall(r'^\d+\.\s+([^\n]+)\n(.*?)(?=^\d+\.|^💡|^📂|^📍|^🔜|\Z)',text,re.M|re.S):
                    mst=re.search(r'^\s*- MST:\s*(\d{1,12})\s*$',body,re.M)
                    dates=re.search(r'공포일:\s*(\d{8})\s*/\s*시행일:\s*(\d{8})',body)
                    if not mst:raise error()
                    title=re.sub(r'\s*\[(?:현행|연혁|시행예정|폐지)[^\]]*\]\s*$','',title).strip()
                    items.append(bibliography(provider,mst[1],title,iso_date(dates[1]) if dates else None,iso_date(dates[2]) if dates else None))
            more=False
        if total and not items and page==1:raise error()
        return {'items':items,'page':page,'total':total,'has_more':more,'status':'CANDIDATES' if items else 'NOT_FOUND',
            'coverage':'korean-law-mcp 조회 후보 · 현행 검색이며 기준일·관할·전체 변경 이력 적용성은 별도 확인',
            'collection_transport':'KOREAN_LAW_MCP','upstream_version':getattr(self._observed,'version',EXPECTED_VERSION),
            'omitted_count':max(0,total-len(items))}

    def detail(self,provider,record_id,article=None,reference_date=None):
        from .law_sources import bibliography,iso_date
        if provider not in {'LAW','ORDIN'} or not re.fullmatch(r'\d{1,12}',record_id):raise error('INVALID_INPUT',status=422)
        if article and not re.fullmatch(r'제\d{1,4}조(?:의\d{1,3})?',article):raise error('INVALID_ARTICLE','제N조 형식의 본문 조문 번호를 확인하세요. 부칙은 별도 검토가 필요합니다.',422)
        if provider=='ORDIN':
            args={'id':record_id}
            if article:args['jo']=article
            text=self.call('execute_tool',{'tool_name':'get_ordinance','params':args})
        else:
            args={'mst':record_id}
            if article:args['jo']=article
            # Fixed record ID is preserved; do not silently remap a selected MST.
            text=self.call('get_law_text',args)
        label='자치법규명' if provider=='ORDIN' else '법령명'
        title=re.search(r'^'+label+r':\s*([^\n]+)',text,re.M)
        if not title:raise error()
        field=lambda k: (re.search(r'^'+k+r':\s*([^\n]+)',text,re.M)[1] if re.search(r'^'+k+r':\s*([^\n]+)',text,re.M) else None)
        result=bibliography(provider,record_id,title[1].strip(),iso_date(field('공포일')),iso_date(field('시행일')),field('자치단체'))
        # Never expose the server's credential-bearing API links or its next-tool instructions.
        text=re.sub(r'(?im)^.*(?:[?&](?:amp;)?OC=|apiKey\s*[:=]|apikey\s*[:=]).*$', '',text)
        text='\n'.join(line for line in text.splitlines() if not line.lstrip().startswith(('💡','🔜')))
        if article:require_article_body(text,article,allow_plain_heading=provider=='LAW')
        result.update(body=text,view_text=text,attachments=[],attachment_status='ANNEX_CONTENT_NOT_VERIFIED',
            collection_status='PARTIAL_BODY',collection_transport='KOREAN_LAW_MCP',upstream_version=getattr(self._observed,'version',EXPECTED_VERSION),
            body_completeness='MCP_ARTICLE_NOT_CERTIFIED_COMPLETE' if article else 'MCP_OVERVIEW_OR_TOC_ONLY',article=article,
            reference_date_requested=reference_date,history_status='CHAIN_NOT_VERIFIED',legal_status='UNKNOWN')
        return result
