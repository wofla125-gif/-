"""Planning review order, separate from legal authority and applicability.

Finding a district-plan title is a lead, never proof of the applicable plan.
Eum viewing provisions and excerpts stay transient and cannot set engine caps.
"""
import re

POLICY='district-first-evidence-1'
ROLES=[('DISTRICT_PLAN','1. 지구단위계획·지침·결정 및 변경'),
       ('LOCAL_ORDINANCE','2. 관할 조례·규칙'),
       ('NATIONAL_FRAMEWORK','3. 국토계획·건축·주택·주차 상위 법령'),
       ('EUM_ACTION','행위제한 부속자료 · 연결된 조례·상위법 조문'),
       ('SITE_RESTRICTION','입지·개별 제한 및 추가 확인'),
       ('SUPPLEMENTARY','기타 후보 · 적용성 선별 필요')]
TOPICS={'coverage_pct':'건폐율','far_pct':'용적률','height':'높이','storeys':'층수',
        'use':'용도','housing':'주택','parking':'주차','setback':'건축선','sunlight':'일조',
        'open_space':'대지 안의 공지','daylight':'채광','separation':'인동','north_sunlight':'정북',
        'height_measurement':'높이 산정','roof':'옥탑'}
DISTRICT=re.compile(r'지구\s*단위\s*계획|상세\s*계획\s*구역')
SPECIAL_PLAN=re.compile(r'공공주택지구|택지개발(?:예정)?지구|도시개발구역|산업단지|경제자유구역|정비구역')
PLAN_DESIGNATION=re.compile(DISTRICT.pattern+'|'+SPECIAL_PLAN.pattern)


def authority(title):
    title=title.strip()
    if '조례' in title and title.endswith('규칙'):return 'LOCAL_RULE'
    if title.endswith('시행령'):return 'PRESIDENTIAL_DECREE'
    if title.endswith('시행규칙'):return 'MINISTERIAL_RULE'
    if title.endswith('조례'):return 'LOCAL_ORDINANCE'
    if title.endswith('규칙'):return 'LOCAL_RULE'
    if title.endswith(('법','법률')):return 'ACT'
    return 'UNCLASSIFIED'


def role(source):
    title=source.get('title','');provider=source.get('provider')
    clue=title+' '+' '.join(x for x in source.get('attachments',[]) if isinstance(x,str))
    if provider=='EUM_ZONE':key='EUM_ACTION';kind='PROVISION_BUNDLE'
    elif provider=='ORDIN':
        key='LOCAL_ORDINANCE';kind=authority(title)
    elif provider=='LAW':key='NATIONAL_FRAMEWORK';kind=authority(title)
    elif authority(title) in ['LOCAL_ORDINANCE','LOCAL_RULE']:
        key='LOCAL_ORDINANCE';kind=authority(title)
    elif authority(title) in ['ACT','PRESIDENTIAL_DECREE','MINISTERIAL_RULE']:
        key='NATIONAL_FRAMEWORK';kind=authority(title)
    elif DISTRICT.search(clue) or '지구계획' in clue:
        key='DISTRICT_PLAN';kind='PLAN_DOCUMENT_CANDIDATE'
    elif any(t in title for t in ['건축법','국토의 계획','주택법','주차장법']):
        key='NATIONAL_FRAMEWORK';kind=authority(title)
    elif any(t in title for t in ['보호','보전','구역','농지','산지','문화유산','토지거래']):
        key='SITE_RESTRICTION';kind='RESTRICTION_CANDIDATE'
    else:key='SUPPLEMENTARY';kind='UNCLASSIFIED'
    return {'role':key,'label':dict(ROLES)[key],'order':[k for k,_ in ROLES].index(key),
            'authority_kind':kind,'applicability':'UNKNOWN','selection_is_application':False}


def priority(source):
    keys=[key for key,_ in ROLES];saved=source.get('planning_review_role')
    order=keys.index(saved) if saved in keys else role(source)['order']
    return (order,source.get('title',''),source.get('provider',''),source.get('record_id',''))


def district_status(sheet, sources=()):
    matches=[z for z in sheet.get('designations',[]) if DISTRICT.search(z.get('name',''))]
    special=[z for z in sheet.get('designations',[]) if SPECIAL_PLAN.search(z.get('name',''))]
    reliable=[z for z in matches if z.get('code') and z.get('group')=='NATIONAL_PLANNING_ACT'
              and not re.search(r'아님|해제|미지정|예정|미수립|입안',z['name'])]
    if reliable:presence='DESIGNATED_ON_CURRENT_SHEET'
    elif special:presence='OTHER_PLAN_DESIGNATION_REVIEW'
    elif matches or sheet.get('incomplete_groups') or sheet.get('status')!='SHEET_COLLECTED':presence='UNKNOWN'
    else:presence='NOT_IDENTIFIED_ON_CURRENT_SHEET'
    plans=list({(s['provider'],s['record_id']):s for s in sources if role(s)['role']=='DISTRICT_PLAN'}.values())
    return {'pnu':sheet['pnu'],'presence':presence,'designation_names':[z['name'] for z in matches+special],
            'tracking':'CANDIDATES_REQUIRE_PARCEL_DATE_ATTACHMENT_REVIEW' if plans else 'PLAN_DOCUMENTS_MISSING' if matches or special else 'CHECK_DESIGNATION_AND_USE_ACTION_RESTRICTIONS',
            'plan_candidate_ids':[{'provider':s['provider'],'record_id':s['record_id']} for s in plans],
            'plan_absence_confirmed':False,'fallback_is_statutory_approval':False,
            'special_plan_designation_verified':False,
            'required_documents':['결정·변경 고시와 변경 이력','해당 획지의 결정조서','시행지침·지구단위계획지침','획지·건축물 등 계획도','기준일·경과조치·필지 저촉 범위'],
            'reason':'갑지의 지정 확인과 실제 적용 계획·지침 확보는 별개입니다. 검색 결과 없음은 지구단위계획 없음이 아닙니다.'}


def sections(block, reference):
    """Read Eum's law/ordinance headings and body only for local transient viewing."""
    result=[];law=None;locator=None
    def walk(parent):
        nonlocal law,locator
        for child in parent.children:
            if not hasattr(child,'tag'):continue
            titles=list(child.find('span','SPAN_JO_TITLE')) if child.tag=='p' else []
            if titles:
                law=titles[0].text()[:300] if len(titles)==1 and titles[0].text() else None
                locator=child.text().replace(law,'',1).strip()[:120] if law else None
                continue
            if child.attrs.get('id')=='ArService_law':
                text=child.text();head=re.match(r'^(제\s*\d+\s*조(?:의\s*\d+)?\s*\([^()]{1,200}\))',text)
                if law and text:
                    found=[key for key,word in TOPICS.items() if word in text or word in (locator or '')]
                    result.append({'law_title':law,'article_title':head[1] if head else locator or '조문 제목 확인 필요',
                                   'authority_kind':authority(law),'topics':found,'reference':reference,
                                   'view_text':text[:12000],'truncated':len(text)>12000,
                                   'applicability':'UNKNOWN','retention':'TRANSIENT_ONLY','original_law_verified':False})
                law=None;locator=None;continue
            walk(child)
    walk(block)
    # Ordinances make delegated local values easier to find; this is reading order.
    ordered=sorted(result,key=lambda s:(0 if s['authority_kind'] in ['LOCAL_ORDINANCE','LOCAL_RULE'] else 1,
                                       0 if any(x in s['topics'] for x in ['coverage_pct','far_pct']) else 1,s['law_title'],s['article_title']))
    budget=60000
    for section in ordered:
        body=section['view_text'];take=min(len(body),budget) if section['topics'] else 0
        section['view_text']=body[:take];section['truncated']=section['truncated'] or take<len(body)
        budget-=take
    return ordered


def describe(sheet, sources):
    return {'policy':POLICY,'district_plan':district_status(sheet,sources),
            'review_order':[{'role':k,'label':v} for k,v in ROLES],
            'legal_relation':'검토 순서는 법적 우열이 아닙니다. 지구단위계획·조례·상위 법령의 위임·특례·충돌·시점·공간 적용성을 함께 확인합니다.',
            'all_candidates_are_rules':False,'engine_values_changed':False,
            'legal_relation_references':[
                {'title':'국토계획법 제54조 · 지구단위계획 준수','url':'https://www.law.go.kr/LSW/lsSideInfoP.do?docCls=jo&joBrNo=00&joNo=0054&lsiSeq=284013&urlMode=lsScJoRltInfoR'},
                {'title':'국토계획법 제77조 · 건폐율과 조례 위임','url':'https://www.law.go.kr/LSW/lsSideInfoP.do?docCls=jo&joBrNo=00&joNo=0077&lsiSeq=284013&urlMode=lsScJoRltInfoR'},
                {'title':'국토계획법 제78조 · 용적률과 조례 위임','url':'https://www.law.go.kr/LSW/lsLawLinkInfo.do?chrClsCd=010202&lsId=009294&lsJoLnkSeq=900649307&print=print'},
                {'title':'법제처 · 조례와 지구단위계획 관계(개별 해석례)','url':'https://www.moleg.go.kr/lawinfo/nwLwAnInfo.mo?cs_seq=366954&mid=a10106020000'}]}
