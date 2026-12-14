"""Expose missing site rules before automatic layout; titles do not resolve rules."""
from .height_budget import scenarios
from .design_orientation import POLICY as ORIENTATION

VERSION='site-rules-before-layout-1'
TOPICS=[('COVERAGE','건폐율'),('FAR','용적률'),('BOUNDARY_SETBACK','대지 안의 공지·건축선'),
        ('HEIGHT','최고높이·높이 산정 기준'),('DAYLIGHT_BOUNDARY','채광창 방향 대지경계 이격'),
        ('NORTH_SUNLIGHT','정북 일조 이격'),('BUILDING_SEPARATION','인동거리')]


def inspect(project,versions=()):
    rules=project.get('real_rules')
    enabled={}
    if rules:
        from .real_rules import validate_record,binding
        validate_record(rules)
        if rules['binding_sha256']==binding(project) and project['site'].get('boundary_is_current'):
            enabled={r['kind']:r for r in rules['decisions'] if r['calculation_enabled']}
    rows=[]
    for key,title in TOPICS:
        rule=enabled.get(key)
        rows.append({'kind':key,'title':title,'value':rule['value'] if rule else None,
            'policy_connected':bool(rule and rule.get('policy') and key in ('DAYLIGHT_BOUNDARY','NORTH_SUNLIGHT','BUILDING_SEPARATION')),
            'height_measurement_connected':bool(key=='HEIGHT' and rule and rule.get('policy')),
            'unit':rule['unit'] if rule else None,'source':{'title':rule['source']['title'],'reference':rule['source']['reference'],'clause':rule['clause']} if rule else None,
            'status':'CONDITIONAL_INPUT' if rule else 'UNRESOLVED',
            'reason':('검토한 경계·기준고·거리 정책이 독립 계산기에 연결됨. 법규 적용 승인 아님.' if key in ('DAYLIGHT_BOUNDARY','NORTH_SUNLIGHT','BUILDING_SEPARATION') else '소유 검토 조건 연결됨. 필지별 계획·조례·상위법 적용성 자동 검수와 공간 적용 범위는 별도입니다.') if rule else '이 필지에 적용할 근거·수치·기준일·예외가 계산 규칙으로 연결되지 않았습니다.'})
    # Current source discovery has no completed hierarchy/spatial applicability contract.
    # A filled scalar rule set cannot impersonate those missing implementations.
    blockers=['지구단위계획·지침·변경 이력의 필지 적용성 판정 연결',
              '대지 안의 공지·건축선의 경계별 적용',
              '채광창 대지경계·정북 일조·인동거리 전체 정책 연결',
              '규정별 기준면·옥탑·필로티 산입과 층 프로필 연결']
    from .height_profiles import preview as profile_preview
    from .height_measurement import budget as measurement_budget
    measurement=measurement_budget(enabled['HEIGHT']) if 'HEIGHT' in enabled else None
    arithmetic=scenarios(max(0,measurement['available_profile_height_m']) if measurement else None,enabled.get('STOREYS',{}).get('value'))
    arithmetic['height_measurement']=measurement
    from .floor_profiles import catalog
    required={'HEIGHT','COVERAGE','FAR','BOUNDARY_SETBACK','AREA_POLICY','PARKING_DEMAND','DAYLIGHT_BOUNDARY','NORTH_SUNLIGHT','BUILDING_SEPARATION'}
    missing_calculation=sorted(required-set(enabled))
    from .building_uses import NAMES
    planned_use=project.get('regulations',{}).get('context',{}).get('planned_use')
    unsupported_use=planned_use in NAMES and planned_use != '공동주택'
    if unsupported_use:
        missing_calculation.append('BUILDING_USE_GENERATOR')
        blockers.insert(0,'선택 용도의 자동 배치 엔진 연결: 현재 공동주택 배치만 지원')
    executable=catalog(project,versions) if not missing_calculation else []
    conditional=bool(executable)
    return {'can_search_conditionally':conditional,'conditional_missing':missing_calculation,'executable_profile_count':len(executable),'version':VERSION,'input_revision':project['revision'],'status':'NEEDS_SITE_RULES','can_generate_design':False,
        'review_order':['DISTRICT_PLAN_AND_GUIDELINES','MUNICIPAL_ORDINANCE','NATIONAL_LAWS_AND_DECREES'],
        'review_order_is_legal_priority':False,'conditions':rows,'blockers':blockers,
        'height_budget':arithmetic,
        'height_profiles':profile_preview(project,versions,enabled),
        'orientation':ORIENTATION,'legal_status':'UNKNOWN',
        'reason':'선택한 건축물 용도는 저장했습니다. 현재 자동 배치는 공동주택용이며, 이 용도의 배치 생성은 아직 지원하지 않습니다.' if unsupported_use else '연결된 조건과 등록 평면의 파생 층 구성으로 조건부 배치를 탐색합니다. 법규 적합 확정·구조/피난 승인은 아닙니다.' if conditional else '배치 전 법규·높이·거리 조건, 공통 표고 좌표계와 옥탑 평면 연결이 필요합니다. 시험 주동으로 자동 대체하지 않습니다.'}
