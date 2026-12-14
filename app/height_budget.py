"""Height-first scenario arithmetic. Does not create or modify library drawings."""
from decimal import Decimal, ROUND_FLOOR
from itertools import product

VERSION='height-first-scenarios-1'


def scenarios(height_limit_m, storeys_limit=None):
    result={'version':VERSION,'typical_storey_height_m':2.85,'assumption_source':'USER_INSTRUCTION_2026_10_30',
        'height_limit_m':height_limit_m,'storeys_limit':storeys_limit,'legal_storeys':None,
        'status':'HEIGHT_LIMIT_MISSING' if height_limit_m is None else 'CONDITIONAL_HEIGHT_BUDGET',
        'rows':[],'creates_library_profiles':False,
        'pending':['규정별 높이 기준면·고저차','옥탑·필로티 높이 및 층수 산입','층별 용도·구조·피난·설비','등록 기준층과 고정 층 구성 연결']}
    if height_limit_m is None:return result
    cap=Decimal(str(height_limit_m))
    if not cap.is_finite() or cap<0:raise ValueError('Invalid height limit')
    if storeys_limit is not None and (isinstance(storeys_limit,bool) or int(storeys_limit)!=storeys_limit or storeys_limit<0):
        raise ValueError('Invalid storeys limit')
    for lower_count in (1,2):
        for lower in product((3,4),repeat=lower_count):
            for roof in (3,4):
                available=cap-sum(lower)-roof
                if available<0:continue
                typical=int((available/Decimal('2.85')).to_integral_value(rounding=ROUND_FLOOR))
                if storeys_limit is not None:typical=min(typical,int(storeys_limit)-lower_count)
                if typical<0:continue
                body=Decimal(sum(lower))+typical*Decimal('2.85')
                result['rows'].append({'lower_storey_heights_m':list(lower),'typical_storey_height_m':2.85,
                    'typical_storey_count':typical,'body_storeys':lower_count+typical,
                    'roof_structure_height_m':roof,'body_height_m':float(body),'physical_top_height_m':float(body+roof),
                    'unused_height_m':float(cap-body-roof),'roof_height_treatment':'FULLY_RESERVED_PLANNING_ASSUMPTION',
                    'roof_statutory_storey_count':None,'legal_height_m':None,'legal_status':'UNKNOWN'})
    return result
