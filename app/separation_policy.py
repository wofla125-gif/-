"""Dated, source-linked general-case planning profiles, never legal approval.

PNU selects jurisdiction, not district-plan applicability. No municipal match
means no substituted national default. With no project legal review date,
the clearly labelled dated research snapshot is used for this trial only.
"""
import json
from pathlib import Path
from datetime import datetime, timezone, timedelta

from .geometry import canonical_hash

VERSION = 'separation-planning-profiles-1'
REVIEWED_ON = '2026-10-29'
NATIONAL = {
    'title': '건축법 시행령 제86조제3항제2호', 'effective_from': '2026-10-06',
    'reference': 'https://www.law.go.kr/LSW/lsSideInfoP.do?docCls=jo&joBrNo=00&joNo=0086&lsiSeq=290833&urlMode=lsScJoRltInfoR',
}
PROFILES = {
    'SEOUL': {'label':'서울특별시', 'ratio':0.5, 'effective_from':'2026-10-01', 'ordin_seq':'2171799', 'article':'제35조제4항'},
    'NAMYANGJU': {'label':'남양주시', 'ratio':1.0, 'effective_from':'2026-05-15', 'ordin_seq':'2129563', 'article':'제30조제3항·제4항'},
    'HANAM': {'label':'하남시', 'ratio':1.0, 'effective_from':'2025-10-02', 'ordin_seq':'2076419', 'article':'제34조제3항'},
}


def jurisdiction(pnu):
    if len(pnu)!=19 or not pnu.isdecimal():return None
    if pnu.startswith('11'):return 'SEOUL'
    return {'41360':'NAMYANGJU','41450':'HANAM'}.get(pnu[:5])


def resolve(project):
    pnus=project['site']['selected_parcel_ids']
    areas={jurisdiction(p) for p in pnus}
    key=next(iter(areas)) if len(areas)==1 else None
    profile=PROFILES.get(key)
    supplied=project.get('regulations',{}).get('context',{}).get('reference_date')
    reference=str(supplied or REVIEWED_ON)
    ratio=None;reason=None
    if not profile:reason='선택 필지 관할의 조례 검토본이 없거나 관할이 혼합되어 일반 배율을 선택하지 않았습니다.'
    elif not max(profile['effective_from'],NATIONAL['effective_from'])<=reference<=REVIEWED_ON:
        reason='기준일에 대응하는 조례·시행령 검토 버전이 없습니다. 이전/미래 시점에 현행 배율을 소급하지 않습니다.'
    elif project.get('business_scope',{}).get('business_mode','GENERAL_NEW_CONSTRUCTION')!='GENERAL_NEW_CONSTRUCTION':
        reason='일반 신축 외 사업방식의 특례는 이 검토본의 범위 밖입니다.'
    else:ratio=profile['ratio']
    sources=[dict(NATIONAL),{'title':'법제처 해석21-0403 · 상대 무채광 동의 부분 높이 포함',
                             'answered_on':'2021-10-15',
                             'reference':'https://www.moleg.go.kr/lawinfo/nwLwAnInfo.mo?cs_seq=428361&mid=a10106020000'},
                            {'title':'법제처 해석21-0590 · 작은 창과 측벽의 구분','answered_on':'2021-12-01',
                             'reference':'https://www.moleg.go.kr/lawinfo/nwLwAnInfo.mo?cs_seq=429140&mid=a10106020000'}]
    if profile:sources.append({'title':profile['label']+' 건축 조례 '+profile['article'],
                              'effective_from':profile['effective_from'],
                              'reference':'https://www.law.go.kr/LSW/ordinInfoR.do?ordinSeq='+profile['ordin_seq']+'&chrClsCd=010202'})
    proof=json.loads((Path(__file__).resolve().parents[1]/'config/separation-sources.json').read_text(encoding='utf-8'))
    for source in sources:
        source['research_response_sha256']=next((s['response_sha256'] for s in proof['sources'] if s['reference']==source['reference']),None)
    result={'version':VERSION,'profile':key or 'UNRESOLVED','jurisdiction':profile['label'] if profile else None,
            'reference_date':reference,'reference_date_origin':'PROJECT' if supplied else 'RESEARCH_SNAPSHOT',
            'latest_law_recheck_needed':str(datetime.now(timezone(timedelta(hours=9))).date())>REVIEWED_ON,
            'reviewed_on':REVIEWED_ON,'daylight_height_ratio':ratio,
            'mode':'CONDITIONAL_GENERAL_CASE','legal_scope_verified':False,'legal_status':'UNKNOWN',
            'building_kind':'ORDINARY_APARTMENT_ASSUMPTION','sources':sources,'unresolved_reason':reason,
            'review_order':['DISTRICT_PLAN_AND_GUIDELINES','MUNICIPAL_ORDINANCE','ENABLING_NATIONAL_LAW'],
            'pending':['지구단위계획·사업지구 지침의 적용 및 변경 이력','대지별 공동주택 적용성·용도지역·인허가 경과조치',
                       '법정 지표면·높이 기준','측벽/채광창/주개구부 분류','낮은 동·부대복리시설·도로 사이 배치 예외','동지 전 세대 연속2시간 일조 대체 검증'],
            'assumption':'일반 아파트·동일 기준고의 기획 모델에 조문 일반기준을 적용하며 예외 완화를 자동 적용하지 않음'}
    result['sha256']=canonical_hash(result)
    return result
