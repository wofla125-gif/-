"""Server-built transient source scenarios consumed by independent arithmetic.

This module never constructs an owner RuleSet, persists a provider result, or
claims a dated source row is the current site's applicable rule. Inputs come
only from the same server-fetched, revision-bound legal-resolution request.
"""
from collections import defaultdict
from datetime import date
import math
import re

from .geometry import canonical_hash
from .height_budget import scenarios as height_scenarios
from .notice_followup import compare_sheet_altitude, dated_density, review_changes

VERSION = 'source-condition-scenarios-1'
HEIGHT_REMAINING = [
    '고시 이후 기준일까지 변경·폐지·승계 이력',
    '현재 필지 경계와 획지 전체 범위의 일치',
    '현재 사업방식·계획용도에 대한 적용성',
    '별도 높이 규제·특례와의 관계',
    '높이 기준면·고저차·옥탑 및 필로티 산입',
    '등록 주동의 실제 층별 원장·구조·피난 조건',
]


def _day(value):
    try: return date.fromisoformat(str(value))
    except (ValueError, TypeError): return None


def _number(value):
    return (type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 1_000_000)


def _hash(value):
    return isinstance(value,str) and bool(re.fullmatch('[0-9a-f]{64}',value))


def _source(row):
    source = row.get('source') or {}
    return {**{key: source.get(key) for key in ('provider','record_id','title','reference','issued_on','notice_number')},
            'page':row.get('page'),'document_sha256':row.get('document_sha256'),
            'text_sha256':row.get('text_sha256')}


def _row_error(row, parcel, when, planned_use):
    binding = row.get('parcel_binding') or {}
    if (binding.get('status') != 'EXACT_ADDRESS_ROW_MATCH' or binding.get('pnu') != parcel['pnu']
            or binding.get('location') != parcel.get('location') or not binding.get('row_key')
            or binding.get('row_state') != 'CHANGED' or binding.get('plan_block') != row.get('plan_block')
            or not binding.get('verified_by')):
        return '고시의 해당 행과 현재 선택 지번의 직접 대조가 필요합니다.'
    if not planned_use or binding.get('planned_use') != planned_use:
        return '고시 행의 건축물 용도와 현재 계획용도가 다릅니다.'
    source = row.get('source') or {}
    issued = _day(source.get('issued_on'))
    if not issued or not when or issued > when:
        return '고시 발행일과 검토 기준일을 대조하지 못했습니다.'
    if (not _hash(row.get('document_sha256')) or not _hash(row.get('text_sha256'))
            or type(row.get('page')) is not int or row['page'] < 1
            or not source.get('reference') or not source.get('record_id')
            or not row.get('plan_block') or not _number(row.get('value'))):
        return '문서·쪽·획지·원문 해시 또는 수치의 결속이 불완전합니다.'
    if (row.get('status') != 'SOURCE_TEXT_CANDIDATE' or row.get('retention') != 'TRANSIENT_ONLY'
            or row.get('scope') != 'DATED_PARCEL_PLAN_ROW'):
        return '독립 파서가 확인한 지번별 변경 행이 아닙니다.'
    if ((row['kind']=='height_m' and (row.get('unit')!='m' or row.get('tier')!='FACILITY_HEIGHT'))
            or (row['kind']=='max_floors' and (row.get('unit')!='storeys'
                or row.get('tier')!='FACILITY_STOREYS' or int(row['value'])!=row['value']))):
        return '최고높이·최고층수 열 또는 단위를 확인하지 못했습니다.'
    return None


def _height_cases(parcel, when, planned_use):
    grouped=defaultdict(list); blocked=[]; result=[]; invalid_groups=set()
    for row in parcel.get('source_observations',[]):
        if row.get('kind') not in ('height_m','max_floors'):continue
        source=row.get('source') or {}; binding=row.get('parcel_binding') or {}
        key=(source.get('provider'),source.get('record_id'),source.get('reference'),source.get('issued_on'),
             row.get('document_sha256'),row.get('text_sha256'),row.get('page'),row.get('plan_block'),binding.get('row_key'))
        reason=_row_error(row,parcel,when,planned_use)
        if reason:
            blocked.append({'pnu':parcel['pnu'],'kind':'HEIGHT','reason':reason})
            invalid_groups.add(key)
            continue
        # Never join rows across publications, documents, pages, blocks, or
        # different current/previous table rows just because values look alike.
        grouped[key].append(row)
    for key,rows in grouped.items():
        if key in invalid_groups:continue
        heights={row['value'] for row in rows if row['kind']=='height_m'}
        floors={row['value'] for row in rows if row['kind']=='max_floors'}
        if len(heights)!=1 or len(floors)>1:
            blocked.append({'pnu':parcel['pnu'],'kind':'HEIGHT','reason':'같은 문서·행의 높이/층수 값이 누락되었거나 서로 충돌합니다.'})
            continue
        height=next(iter(heights)); storeys=next(iter(floors)) if floors else None
        # The shared arithmetic caps BODY floors. Reserve one physical roof
        # segment until statutory exemption is established, as height_profiles does.
        calculation=height_scenarios(height,max(0,int(storeys)-1) if storeys is not None else None)
        calculation['source_storeys_limit']=storeys
        calculation['roof_storey_assumption']='ONE_SEGMENT_RESERVED_NO_EXEMPTION_ASSUMED'
        for row in calculation['rows']:
            row['physical_segments_count']=row['body_storeys']+1
        basis=rows[0]
        case={'kind':'DATED_PLAN_HEIGHT','pnu':parcel['pnu'],'location':parcel.get('location'),
              'title':'이 고시 행을 전제로 한 층 구성 계산','source':_source(basis),'plan_block':basis['plan_block'],
              'values':{'height_limit_m':height,'storeys_limit':storeys},
              'source_observation_status':'EXACT_ADDRESS_ROW_MATCH',
              'scenario_basis':'DATED_ROW_NOT_CURRENT_APPLICABILITY',
              'assumptions':['기준층 2.85m, 하부 1~2개 층 각각 3m 또는 4m',
                             '옥탑 높이 3m 또는 4m를 모두 예약하고 층수 한 구간을 보수적으로 확보'],
              'remaining_checks':HEIGHT_REMAINING + ([] if floors else ['별도 최고층수 조건 미확인']),
              'calculation':calculation,'site_applicability':'UNKNOWN','legal_status':'UNKNOWN',
              'conditional_arithmetic_enabled':True,'layout_calculation_enabled':False,
              'retention':'TRANSIENT_ONLY','persistable':False}
        case['notice_review']=review_changes(parcel,basis,when)
        case['dated_density']=dated_density(parcel,basis,height,storeys)
        case['sheet_altitude_comparison']=compare_sheet_altitude(parcel,calculation['rows'],when)
        case['id']=canonical_hash(case)
        result.append(case)
    return result,blocked


def compile_scenarios(project, dossier):
    selected=project['site']['selected_parcel_ids']
    effective_use=dossier.get('planned_use')
    output={'format':'SOURCE_CONDITION_SCENARIOS_1','version':VERSION,
            'project_id':project['id'],'input_revision':project['revision'],
            'parcel_ids':list(selected),'reference_date':dossier.get('reference_date'),
            'planned_use':effective_use,'business_scope':project.get('business_scope'),
            'scenarios':[],'base_conditions':[],'blocked':[],
            'layout_calculation_enabled':False,'legal_status':'UNKNOWN','actual_approval':False,
            'retention':'TRANSIENT_ONLY','persistable':False}
    when=_day(dossier.get('reference_date'))
    valid=(dossier.get('format')=='SITE_LEGAL_DOSSIER_1' and when is not None
           and dossier.get('input_revision')==project['revision'] and dossier.get('project_id')==project['id']
           and len(selected)==len(set(selected)) and sorted(dossier.get('parcel_ids',[]))==sorted(selected)
           and project['regulations']['context'].get('planned_use')==effective_use)
    if not valid:
        output['blocked'].append({'pnu':None,'kind':'ALL','reason':'현재 프로젝트·필지·기준일에 결속된 조회 결과가 아닙니다.'})
    else:
        parcels=dossier.get('parcels',[])
        for pnu in selected:
            matching=[p for p in parcels if p.get('pnu')==pnu]
            if (len(matching)!=1 or matching[0].get('reference_date')!=dossier['reference_date']
                    or matching[0].get('planned_use')!=effective_use):
                output['blocked'].append({'pnu':pnu,'kind':'ALL','reason':'이 필지의 현재 기준일·용도 조회가 없거나 중복됩니다.'})
                continue
            parcel=matching[0]
            cases,blocked=_height_cases(parcel,when,effective_use)
            output['scenarios'].extend(cases);output['blocked'].extend(blocked)
            if not cases and not blocked:
                output['blocked'].append({'pnu':pnu,'kind':'HEIGHT','reason':'같은 문서 행에서 지번과 최고높이를 대조한 자료가 아직 없습니다.'})
            for kind in ('COVERAGE','FAR'):
                field=parcel.get('fields',{}).get(kind,{})
                picks=[c for c in field.get('candidates',[]) if c.get('source_condition_enabled')
                       and c.get('status')=='VERIFIED_BASE_CANDIDATE' and not c.get('unresolved_reasons')
                       and c.get('source',{}).get('provider')=='ORDIN'
                       and c.get('unit')=='percent' and _number(c.get('value'))]
                if not picks:continue
                # Distinct authorities and clauses are alternatives to inspect,
                # never a minimum/maximum or a site-wide merged cap.
                for candidate in picks:
                    base={'pnu':pnu,'location':parcel.get('location'),'kind':kind,
                          'value':candidate['value'],'unit':'percent','source':candidate['source'],
                          'clause':candidate['clause'],'scope':'ORDINANCE_BASE_NOT_SITE_APPLIED',
                          'remaining_checks':['지구단위계획·사업계획 조건과의 관계','특례·완화·다른 지정사항 적용성'],
                          'calculation_enabled':False,'legal_status':'UNKNOWN'}
                    if base not in output['base_conditions']:output['base_conditions'].append(base)
        output['all_parcels_collected']=not dossier.get('failures') and sorted(p['pnu'] for p in parcels)==sorted(selected) and not any(row['kind']=='ALL' for row in output['blocked'])
    output['sha256']=canonical_hash(output)
    return output
