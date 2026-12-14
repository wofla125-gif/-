"""Transient, narrowly identified statutory clauses for source-grounded AI review.

Pure statutory text is separated from Eum's editorial tags, maps and attachments.
Article7(1) is a basis for those legal clauses, not for every government webpage.
No raw clause, quote or extracted candidate value is retained in a planning version.
These candidates are never a RuleSet, legal approval or silently applied engine cap.
"""
import re
from decimal import Decimal
from datetime import date
from typing import Literal

from pydantic import Field

from .models import StrictInput
from .geometry import GeometryError, canonical_hash
from .law_sources import Page, Node
from .parcel_laws import ZONE_ID, ZONE_CONTENT, zone_name, verify_associations
from .regulations import SourceChoice
from .vworld import ProviderError

RIGHTS='COPYRIGHT_ACT_ART7_1_PURE_STATUTORY_TEXT'
RIGHTS_REFERENCE='https://www.law.go.kr/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1033063839'
FIELDS={'coverage_limit_percent':'건폐율','far_limit_percent':'용적률','maximum_storeys':'층수','maximum_exclusive_area_m2':'전용면적'}
LIMIT=60000
METADATA_REASON='서지 연결만 포함한 계획 입력. 순수 법령 조문의 일시 해석은 별도 경로이며 실제 적용성 검수 전 수치 후보를 계산에 적용하지 않음'
PURE_REASON='순수 법령 조문만 일시 분석. 갑지·지도·면적·가이드·제3자 첨부는 제외. 기준일·전체 위계·필지별 적용성 검수 전 수치 후보는 계산에 적용하지 않음'


class ClauseSuggestion(StrictInput):
    article_id: str = Field(min_length=1,max_length=100)
    paragraph_no: int = Field(ge=0,le=500,strict=True)
    field: Literal['coverage_limit_percent','far_limit_percent','maximum_storeys','maximum_exclusive_area_m2']
    value: float = Field(gt=0,le=100000,allow_inf_nan=False)
    quote: str = Field(min_length=5,max_length=1500)


class InterpretationReceipt(StrictInput):
    field: Literal['coverage_limit_percent','far_limit_percent','maximum_storeys','maximum_exclusive_area_m2']
    source_id: str = Field(pattern=r'^parcel_EUM_ZONE_[0-9]{5}_(?:U[A-Z0-9]{5}|ZA[0-9]{4})$')
    article_id: str = Field(pattern=r'^parcel_EUM_ZONE_[0-9]{5}_(?:U[A-Z0-9]{5}|ZA[0-9]{4}):a[0-9]{1,4}$')
    article_title: str = Field(min_length=5,max_length=310)
    law_title: str = Field(min_length=1,max_length=200)
    paragraph_no: int = Field(ge=0,le=500,strict=True)
    article_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    quote_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    parcel_ids: list[str] = Field(min_length=1,max_length=100)
    selected_pnu_set_complete: bool
    reference_date: date | None
    version_status: Literal['EUM_PROVISION_VERSION_NOT_INDEPENDENTLY_VERIFIED']
    status: Literal['TEXT_VERIFIED_APPLICABILITY_UNKNOWN']
    calculation_applied: Literal[False]
    review_required_reasons: list[Literal['OTHER_PARAGRAPH_EXCEPTION_OR_CROSS_REFERENCE','VERSION_DATE_NOT_VERIFIED','APPLICABILITY_NOT_VERIFIED','PARCEL_SCOPE_PARTIAL']] = Field(min_length=2,max_length=4)
    rights_basis: Literal['COPYRIGHT_ACT_ART7_1_PURE_STATUTORY_TEXT']
    reference: str = Field(max_length=300)


def validate_retained_context(context):
    from pydantic import ValidationError
    def invalid():raise GeometryError('PLANNING_SOURCE_RETENTION','계획 기록에 일시 조문·인용·해석 수치 또는 허용하지 않은 출처 메타데이터가 있습니다.')
    allowed_context={'policy','project_id','input_revision','input_dependencies','data_class','input_address','reference_case','instruction','evidence','bound_constraints','sources','parcel_scope','regulatory_basis','source_interpretation','templates','failure_feedback','design_feedback','missing_inputs','default_preferences','preference_policy','legal_status'}
    allowed_context.add('owner_reviewed_rules')
    if not isinstance(context,dict) or set(context)-allowed_context:invalid()
    if context.get('owner_reviewed_rules'):
        from .real_rules import validate_record
        validate_record(context['owner_reviewed_rules'])
    def walk(value):
        if isinstance(value,dict):
            if {'legal_text_inputs','paragraphs','quote','source_suggestions','original_legal_text'} & {str(k).casefold() for k in value}:invalid()
            for item in value.values():walk(item)
        elif isinstance(value,list):
            for item in value:walk(item)
    walk(context)
    data=context.get('source_interpretation')
    if data is None:return
    allowed={'status','body_transfer_status','policy_reference','rights_reference','reason','packet_count','gaps','retained_originals','actual_applicability','receipts'}
    if not isinstance(data,dict) or set(data)-allowed:invalid()
    if any(not isinstance(data.get(k),str) for k in ['status','body_transfer_status','reason']):invalid()
    if data.get('status') not in {'METADATA_LEADS_ONLY','NO_PARCEL_BASIS','PURE_STATUTE_INPUTS_AVAILABLE','PURE_STATUTE_INPUTS_UNAVAILABLE','TEXT_MATCH_VERIFIED_APPLICABILITY_PENDING'}:invalid()
    if data.get('body_transfer_status') not in {'NOT_AUTHORIZED_PER_DOCUMENT','NO_ORIGINALS_IN_METADATA_BASIS','PURE_ART7_STATUTORY_SPANS_ONLY'}:invalid()
    if data.get('reason') not in {METADATA_REASON,PURE_REASON,'자료별 공공누리·재이용 범위와 실제 적용성 검수 전. 갑지·제공 조문 원문은 외부 AI에 전송하지 않음'}:invalid()
    if 'packet_count' in data and (type(data['packet_count']) is not int or not 0<=data['packet_count']<=100):invalid()
    if data.get('retained_originals',False) is not False or data.get('actual_applicability','UNKNOWN')!='UNKNOWN':invalid()
    if 'rights_reference' in data and data['rights_reference']!=RIGHTS_REFERENCE:invalid()
    if 'policy_reference' in data and data['policy_reference']!='https://www.eum.go.kr/web/lc/bi/biCopyRight.jsp':invalid()
    if not isinstance(data.get('gaps',[]),list) or len(data.get('gaps',[]))>100:invalid()
    if not isinstance(data.get('receipts',[]),list) or len(data.get('receipts',[]))>8:invalid()
    for gap in data.get('gaps',[]):
        if not isinstance(gap,dict) or set(gap)-{'source_id','reason','omitted'} or not isinstance(gap.get('reason'),str) or not re.fullmatch(r'[A-Z0-9_]{1,100}',gap['reason']):invalid()
        if 'source_id' not in gap or gap['source_id'] is not None and (not isinstance(gap['source_id'],str) or not re.fullmatch(r'(?:parcel_EUM_ZONE_[0-9]{5}_(?:U[A-Z0-9]{5}|ZA[0-9]{4})|[0-9]{5}:(?:U[A-Z0-9]{5}|ZA[0-9]{4}))',gap['source_id'])):invalid()
        if 'omitted' in gap and (type(gap['omitted']) is not int or not 0<=gap['omitted']<=100):invalid()
    leads={r['key']:r for r in context['evidence'] if r.get('kind')=='PARCEL_SOURCE_LEAD'}
    refs={r['id']:r for r in context['sources']}
    scope=set(context.get('parcel_scope',[]))
    try:
        for raw in data.get('receipts',[]):
            r=InterpretationReceipt.model_validate(raw)
            if (r.source_id not in leads or r.reference!=refs[r.source_id]['url'] or not r.article_id.startswith(r.source_id+':a')
                or not re.fullmatch(r'제\d+조(?:의\d+)?\s*\([^()]{1,300}\)',r.article_title)
                or set(r.parcel_ids)-set(leads[r.source_id]['parcel_ids']) or r.selected_pnu_set_complete!=(set(r.parcel_ids)==scope)
                or len(r.parcel_ids)!=len(set(r.parcel_ids))):invalid()
    except (ValidationError,KeyError,TypeError):invalid()


def normalized(value):return re.sub(r'\s+',' ',value).strip()


def pure_articles(text,record_id,diagnostics=None):
    """Select only provider-labelled statutory spans; never take whole rendered blocks."""
    if not ZONE_ID.fullmatch(record_id):
        raise GeometryError('LEGAL_ARTICLE_ID','지역지구 법령 식별자를 확인하세요.')
    root=Page(text).root
    manages=[n for n in root.find() if n.attrs.get('id')=='ArServiceManage']
    if len(manages)!=1 or len(list(manages[0].find('strong','font_red')))!=1:
        raise ProviderError('LEGAL_ARTICLE_FORMAT','법령 조문 구분을 확인하지 못했습니다.',502)
    zone=next(manages[0].find('strong','font_red')).text()
    law=None;expected=None;articles=[];counts={'body_blocks':0,'complete_blocks':0}
    def walk(node):
        nonlocal law,expected
        for child in node.children:
            if not isinstance(child,Node):continue
            if child.tag=='p' and list(child.find('span','SPAN_JO_TITLE')):
                titles=list(child.find('span','SPAN_JO_TITLE'))
                links=[n for n in child.find('span','SPAN_ALLJO') if any(re.fullmatch(r'node[0-9]+',c) for c in n.attrs.get('class','').split())]
                candidate=titles[0].text() if len(titles)==1 else ''
                match=re.fullmatch(r'-\s*(제\d+조(?:의\d+)?)',links[0].text()) if len(links)==1 else None
                law=candidate if match and re.search(r'(법|법률|시행령|시행규칙|조례|규칙)$',candidate) and not re.search(r'방법|안내|설명|해설|사례|가이드|매뉴얼',candidate) else None
                expected=match[1] if match else None
                continue
            if child.attrs.get('id')=='ArService_law':
                counts['body_blocks']+=1
                # SPAN_ALLJO is the statutory source; lconbtn, hints, links and other
                # editorial/third-party material in the enclosing block are excluded.
                paragraphs=[];complete=True
                for paragraph in child.children:
                    if not isinstance(paragraph,Node):
                        if paragraph.strip():complete=False
                        continue
                    if paragraph.tag!='p':complete=False;continue
                    spans=[n for n in paragraph.children if isinstance(n,Node) and n.tag=='span' and 'SPAN_ALLJO' in n.attrs.get('class','').split()]
                    if len(spans)!=1 or any(n.tag!='br' for n in spans[0].find()):complete=False;continue
                    for other in paragraph.children:
                        if other is spans[0]:continue
                        if isinstance(other,str):
                            if other.strip():complete=False
                        elif not (other.tag=='br' or other.tag=='span' and other.attrs.get('class') in {'lconbtn','lconbtn02','lconbtn03'} and other.text() in {'건폐율','용적률','행위제한','층수·높이제한','건축선(경계)','도로조건(요건)'}):
                            complete=False
                    if spans[0].text():paragraphs.append(spans[0].text())
                heading=re.match(r'^'+re.escape(expected)+r'\s*\([^()]{1,300}\)',paragraphs[0]) if expected and paragraphs else None
                if complete and child.tag=='span' and law and paragraphs and heading:
                    counts['complete_blocks']+=1
                    title=heading[0]  # The complete first paragraph stays transient; retain only its heading.
                    if any(word in title for word in ['건폐율','용적률','층수','높이','주택','면적']):
                        articles.append({'law_title':law,'title':title,'paragraphs':paragraphs,'zone_name':zone,
                                         'article_sha256':canonical_hash({'law':law,'paragraphs':paragraphs}),
                                         'rights_basis':RIGHTS,'rights_reference':RIGHTS_REFERENCE,
                                         'version_status':'EUM_PROVISION_VERSION_NOT_INDEPENDENTLY_VERIFIED'})
                law=None;expected=None
                continue
            walk(child)
    walk(manages[0])
    if diagnostics is not None:diagnostics.update(counts)
    return articles


def packets_for(collector,project,basis):
    packets=[];gaps=[];sheets={};searches={};used=0
    sources=[s for s in (basis or {}).get('sources',[]) if s['provider']=='EUM_ZONE' and s['collection_status']!='FETCH_FAILED']
    # Prefer land-use zones for the first bounded packet, rather than silently
    # treating the bounded packet as the whole legal regime.
    sources.sort(key=lambda s:('주거지역' not in s['title'] and '상업지역' not in s['title'],s['record_id']))
    for source in sources[:4]:
        try:
            ids=sorted({e['pnu'] for e in source.get('parcel_evidence',[])})
            if not ids:continue
            choice=SourceChoice(provider='EUM_ZONE',record_id=source['record_id'],parcel_ids=ids)
            verify_associations(collector,choice,project['site']['selected_parcel_ids'],sheets,searches)
            region,code=source['record_id'].split(':')
            content=collector.request(ZONE_CONTENT,{'AREA_CODE':region,'ucode':code,'carGbn':'all'})
            diagnostics={}
            articles=pure_articles(content.decode('euc-kr',errors='replace'),source['record_id'],diagnostics)
            source_key='parcel_EUM_ZONE_'+source['record_id'].replace(':','_')
            if diagnostics['complete_blocks']<diagnostics['body_blocks']:
                gaps.append({'source_id':source_key,'reason':'SOURCE_ARTICLE_STRUCTURE_PARTIAL'})
            for index,article in enumerate(articles):
                if any(not any(z['code']==code and zone_name(z['name'])==zone_name(article['zone_name']) for z in sheets[p]['designations']) for p in ids):
                    raise ProviderError('LEGAL_ARTICLE_SCOPE','조문과 현재 갑지의 지역지구명이 다릅니다.',502)
                size=sum(len(p) for p in article['paragraphs'])
                if size>15000 or used+size>LIMIT:
                    gaps.append({'source_id':source_key,'reason':'WHOLE_ARTICLE_BUDGET_EXCLUDED'});continue
                packets.append(dict(article,article_id=f'{source_key}:a{index}',source_id=source_key,parcel_ids=ids,
                                    reference=source['reference'],acquired_on=source.get('acquired_on')))
                used+=size
            if not articles:gaps.append({'source_id':source_key,'reason':'PURE_RELEVANT_ARTICLE_NOT_IDENTIFIED'})
        except ProviderError as exc:
            gaps.append({'source_id':source['record_id'],'reason':exc.code})
    if len(sources)>4:gaps.append({'source_id':None,'reason':'SOURCE_PACKET_LIMIT','omitted':len(sources)-4})
    return packets,gaps


def verify_suggestions(suggestions,packets,scope,reference_date):
    by_id={p['article_id']:p for p in packets};seen=set();results=[]
    for suggestion in suggestions:
        s=ClauseSuggestion.model_validate(suggestion)
        key=(s.article_id,s.paragraph_no,s.field)
        packet=by_id.get(s.article_id)
        if key in seen or packet is None or s.paragraph_no>=len(packet['paragraphs']):
            raise GeometryError('AI_LEGAL_SOURCE','AI가 입력에 없거나 중복된 법령 조항을 참조했습니다.')
        seen.add(key)
        quote=normalized(s.quote);actual=normalized(packet['paragraphs'][s.paragraph_no])
        if quote!=actual:
            raise GeometryError('AI_LEGAL_QUOTE','AI의 인용이 선택한 조문 문단 전체와 다릅니다.')
        if sum(normalized(p)==actual for p in packet['paragraphs'])!=1:
            raise GeometryError('AI_LEGAL_COMPLEX','같은 문단이 반복된 조문은 적용 맥락을 확인해야 합니다.')
        zone=zone_name(packet['zone_name'])
        if not zone or zone.replace(' ','') not in quote.replace(' ',''):
            raise GeometryError('AI_LEGAL_SCOPE','해석 문단에 현재 지역지구가 명시되지 않았습니다.')
        # Reject ranges, exceptional treatment and subordinate-document delegation;
        # an arbitrary cropped quote must not hide its surrounding paragraph.
        if re.search(r'다만|불구하고|예외|특례|완화|조례로|별표|이상|내지|[~∼]|부터|이 경우|전단|후단|같은 항|따른',quote):
            raise GeometryError('AI_LEGAL_COMPLEX','범위·예외·다른 근거를 포함한 조항은 독립 적용 검토가 필요합니다.')
        title=packet['title'];field=s.field
        # Full paragraph grammar, not a substring-number extractor. Unsupported
        # conditions, dimensions or composite expressions stay outside this subset.
        prefix=r'(?:[0-9]+[.)]\s*)?'+r'\s*'.join(re.escape(c) for c in zone.replace(' ',''))
        number=r'(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?'
        if field in {'coverage_limit_percent','far_limit_percent'}:
            other='용적률' if field=='coverage_limit_percent' else '건폐율'
            if FIELDS[field] not in title or other in quote:
                raise GeometryError('AI_LEGAL_METRIC','인용 조문의 항목과 계획 수치의 의미가 다릅니다.')
            pattern=prefix+rf'\s*[:：]\s*(?:({number})\s*(?:퍼센트|%)|100분의\s*({number}))\s*이하[.;。]?'
            match=re.fullmatch(pattern,quote)
            value=(match[1] or match[2]) if match else None
        elif field=='maximum_storeys':
            if not any(x in title for x in ['층수','높이']):raise GeometryError('AI_LEGAL_METRIC','층수 조문의 의미를 확인하세요.')
            match=re.fullmatch(prefix+r'\s*[:：]\s*([0-9]+)\s*층\s*이하[.;。]?',quote)
            value=match[1] if match else None
        else:
            if '전용' not in quote:raise GeometryError('AI_LEGAL_METRIC','전용면적이 명시되지 않았습니다.')
            match=re.fullmatch(prefix+rf'\s*[:：]\s*전용\s*면적(?:은|는)?\s*({number})\s*(?:제곱미터|㎡|m²)\s*이하[.;。]?',quote)
            value=match[1] if match else None
        if value is None or Decimal(value.replace(',',''))!=Decimal(str(s.value)):
            raise GeometryError('AI_LEGAL_NUMBER','조문의 단위·상한·유일한 숫자와 AI 해석값이 일치하지 않습니다.')
        # Even a literal numeric match does not settle date, exceptions elsewhere,
        # parcel intersections, permit route, hierarchy or full legal applicability.
        flags=['OTHER_PARAGRAPH_EXCEPTION_OR_CROSS_REFERENCE'] if re.search(r'다만|불구하고|예외|특례|별표|조례로|이 경우', ' '.join(packet['paragraphs'])) else []
        results.append({'field':field,'value':s.value,'source_id':packet['source_id'],'article_id':s.article_id,
                        'article_title':title,'law_title':packet['law_title'],'paragraph_no':s.paragraph_no,
                        'article_sha256':packet['article_sha256'],'quote_sha256':canonical_hash(actual),
                        'parcel_ids':packet['parcel_ids'],'selected_pnu_set_complete':set(packet['parcel_ids'])==set(scope),
                        'reference_date':reference_date,'version_status':packet['version_status'],
                        'status':'TEXT_VERIFIED_APPLICABILITY_UNKNOWN','calculation_applied':False,
                        'review_required_reasons':flags+['VERSION_DATE_NOT_VERIFIED','APPLICABILITY_NOT_VERIFIED']+([] if set(packet['parcel_ids'])==set(scope) else ['PARCEL_SCOPE_PARTIAL']),
                        'rights_basis':RIGHTS,'reference':packet['reference']})
    return results


def retained_receipts(results):
    """No quote, original article or extracted candidate number enters a version."""
    return [{k:v for k,v in r.items() if k!='value'} for r in results]
