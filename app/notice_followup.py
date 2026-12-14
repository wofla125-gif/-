"""Classify later notices relative to one dated plot observation, in memory."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import re


# Reviewed bibliography supplements bounded EUM results for this particular
# source. Dates refer to publication; titles identify the named change area.
_SUPPLEMENT = (
    ('2025-05-15','동대문구고시 제2025-82호','이문·휘경재정비촉진계획(이문3구역) 변경 결정',
     'https://www.eum.go.kr/web/gs/gv/gvGosiDet.jsp?seq=612401'),
    ('2026-02-26','서울특별시고시 제2026-101호','이문·휘경재정비촉진계획(이문4구역) 변경 결정',
     'https://urban.seoul.go.kr/UpisArchive/DATA/PM/pdf/11230NTC202603060004/서울특별시_제2026-101호_고시.pdf'),
)
_ZONE = re.compile(r'([가-힣]+?)\s*(?:제\s*)?(\d+(?:-\d+)?)\s*(?:재정비촉진|정비)?구역')


def _zone(text):
    match=_ZONE.fullmatch(text.strip())
    return (match[1],match[2]) if match else None


def _relationship(source,target):
    named={zone for label in re.findall(r'[（(]([^()（）]+)[）)]',source.get('title','')) if (zone:=_zone(label))}
    if len(named)==1 and target:
        return 'SAME_NAMED_ZONE' if target in named else 'OTHER_NAMED_ZONE'
    if (source.get('plan_trace') or {}).get('exact_lot_matched'):
        return 'LOT_MENTION_IN_BODY'
    return 'SCOPE_UNRESOLVED'


def review_changes(parcel,row,as_of):
    source=row['source']
    start=date.fromisoformat(source['issued_on'])
    target=_zone(row.get('plan_name') or '')
    trace=parcel.get('plan_trace') or {}
    notices=list(trace.get('sources') or [])
    reviewed=(source.get('provider')=='SEOUL_GAZETTE' and source.get('record_id')=='2021-484'
              and parcel['pnu']=='1123010900103720000' and row.get('plan_block')=='6-1')
    if reviewed:
        notices.extend({'issued_on':day,'notice_number':number,'title':title,'reference':url}
                       for day,number,title,url in _SUPPLEMENT)
    later={}
    for notice in notices:
        try: day=date.fromisoformat(notice['issued_on'])
        except (KeyError,TypeError,ValueError):continue
        if not start < day <= as_of or not notice.get('reference'):continue
        relation=_relationship(notice,target)
        key=(notice['reference'].replace('://www.eum.go.kr/','://eum.go.kr/'),day.isoformat())
        entry={k:notice.get(k) for k in ('issued_on','notice_number','title','reference')}
        entry['title']=entry['title'] or '고시 표제 확인 필요'
        entry['relationship']=relation
        entry['lot_mentioned']=bool((notice.get('plan_trace') or {}).get('exact_lot_matched'))
        previous=later.get(key)
        if previous is None or previous['relationship']=='SCOPE_UNRESOLVED':
            entry['lot_mentioned']=entry['lot_mentioned'] or bool(previous and previous['lot_mentioned'])
            later[key]=entry
        elif entry['lot_mentioned']:
            previous['lot_mentioned']=True
    result={'notices':sorted(later.values(),key=lambda item:(item['issued_on'],item['title'])),
            'history_complete':False,'spatial_overlay_verified':False,
            'missing_citations':trace.get('missing_cited_notice_numbers',[]),
            'current_site_limit':None,'calculation_enabled':False}
    if reviewed and as_of>=date(2026,2,26):
        result['project_context']={'label':'휘경2구역 준공인가 2019-06-18 · 이전고시 2019-12-05',
            'reference':'https://www.ddm.go.kr/www/contents.do?key=966',
            'detail':'구청의 기존 사업 이력입니다. 현재 일반 신축의 적용 조건은 별도로 확인해야 합니다.'}
    return result


def dated_density(parcel,row,height,storeys):
    comparison=(parcel.get('site_plan_height_reference') or {}).get('plot_comparison') or {}
    expected={'pnu':parcel['pnu'],'plan_block':row['plan_block'],'page':row['page'],
              'document_sha256':row['document_sha256'],'text_sha256':row['text_sha256'],'issued_on':row['source']['issued_on']}
    if any(comparison.get(key)!=value for key,value in expected.items()):return None
    before=comparison['before']; after=comparison['after']
    if after['height_limit_m']!=height or after['storeys_limit']!=storeys:return None
    area=Decimal(str(after['plot_area_m2']))
    sheet=parcel.get('sheet_area_observation') or {}
    area_check=None
    if (sheet.get('pnu')==sheet.get('returned_pnu')==parcel['pnu'] and sheet.get('status')=='VIEWED_NOT_SURVEYED'
            and sheet.get('reference') and sheet.get('acquired_at')):
        try:
            viewed=Decimal(str(sheet.get('value_m2')))
            if viewed.is_finite() and 0 < viewed <= Decimal('1000000000'):
                area_check={'viewed_m2':float(viewed),'difference_m2':float(viewed-area),
                            'acquired_at':sheet['acquired_at'],'reference':sheet['reference'],
                            'spatial_match_verified':False}
        except InvalidOperation:
            pass
    return {'before':before,'after':after,'same_values':before==after,
            'sheet_area_comparison':area_check,
            'plan_building_lines':comparison.get('plan_building_lines',[]),
            'plot_footprint_budget_m2':float(area*Decimal(str(after['coverage_percent']))/100),
            'plot_far_budget_m2':float(area*Decimal(str(after['far_percent']))/100),
            'basis':'DATED_PLOT_AREA','current_site_area_m2':None,'layout_calculation_enabled':False}


def compare_sheet_altitude(parcel,rows,as_of):
    """Base elevation at equality with one sheet marking; never a permitted cap."""
    names=[entry.get('name','') for entry in parcel.get('other_designations',[]) if '대공방어협조' in entry.get('name','')]
    if len(names)!=1 or not parcel.get('sheet_reference') or not parcel.get('sheet_acquired_at') or not rows:
        return None
    try:
        acquired=datetime.fromisoformat(parcel['sheet_acquired_at'])
        viewed_on=acquired.astimezone(timezone(timedelta(hours=9))).date() if acquired.tzinfo else acquired.date()
    except (TypeError,ValueError):return None
    if viewed_on!=as_of:return None
    label=re.sub(r'\s+','',names[0])
    match=re.fullmatch(r'대공방어협조구역\(해발(\d+(?:\.\d+)?)m\(지반\+건축\+옥탑(?:등)?\)\)(?:<군사기지및군사시설보호법>)?',label,re.I)
    if not match:return None
    altitude=Decimal(match[1])
    if not 0<altitude<=10000:return None
    values=[float(altitude-Decimal(str(row['physical_top_height_m']))) for row in rows]
    return {'marked_altitude_m':float(altitude),'equal_top_base_elevations_m':values,
            'reference':parcel['sheet_reference'],'acquired_at':parcel['sheet_acquired_at'],
            'verified_site_base_elevation_m':None,'legal_building_height_limit_m':None,
            'consultation_outcome':'UNKNOWN','layout_calculation_enabled':False}
