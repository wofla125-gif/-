"""P03 evidence collection and drafts. No registered P05 rule is evaluated here."""
import re
from datetime import date
from decimal import Decimal, localcontext
from typing import Literal

from pydantic import Field, field_validator

from .models import StrictInput
from .geometry import canonical_hash, fingerprint, GeometryError
from .law_sources import public_url
from .vworld import ProviderError

POLICY_VERSION = 'legal-draft-2'
METRICS = {'eligibility': '공동주택 입지', 'coverage_pct': '건폐율', 'far_pct': '용적률', 'height_m': '높이',
           'storeys': '층수', 'road_setback_m': '도로·건축선', 'separation_m': '이격·일조',
           'parking': '주차', 'facilities': '필수 시설·조경·피난·접근'}


class LegalContext(StrictInput):
    business_mode: Literal['GENERAL_NEW_CONSTRUCTION'] = 'GENERAL_NEW_CONSTRUCTION'
    reference_date: date | None = None
    planned_use: str | None = Field(default=None, min_length=1, max_length=150)
    approval_route: str | None = Field(default=None, min_length=1, max_length=150)


class SourceChoice(StrictInput):
    provider: Literal['EUM', 'EUM_ZONE', 'LAW', 'ORDIN']
    record_id: str = Field(min_length=1, max_length=20)
    parcel_ids: list[str] = Field(default_factory=list, max_length=100)

    @field_validator('parcel_ids')
    @classmethod
    def valid_parcels(cls, value):
        from .parcel_laws import pnu_params
        if len(set(value)) != len(value):
            raise ValueError('중복 필지')
        for pnu in value:
            try:
                pnu_params(pnu)
            except ProviderError:
                raise ValueError('PNU 형식') from None
        return value

    @field_validator('record_id')
    @classmethod
    def valid_record(cls, value, info):
        from .parcel_laws import ZONE_ID
        pattern = ZONE_ID if info.data.get('provider') == 'EUM_ZONE' else re.compile(r'^[0-9]{1,12}$')
        if not pattern.fullmatch(value):
            raise ValueError('자료 식별자 형식')
        return value


class IncentiveStep(StrictInput):
    label: str = Field(min_length=1, max_length=100)
    operation: Literal['ADD_PERCENTAGE_POINTS', 'MULTIPLY']
    value: Decimal = Field(gt=0, le=1000, allow_inf_nan=False, max_digits=10, decimal_places=4)
    exclusive_group: str | None = Field(default=None, min_length=1, max_length=100)


class Scenario(StrictInput):
    base_far_pct: Decimal | None = Field(default=None, ge=0, le=10000, allow_inf_nan=False, max_digits=12, decimal_places=4)
    assumed_cap_pct: Decimal | None = Field(default=None, ge=0, le=10000, allow_inf_nan=False, max_digits=12, decimal_places=4)
    steps: list[IncentiveStep] = Field(default_factory=list, max_length=20)


class RuleDraftInput(StrictInput):
    expected_revision: int = Field(ge=1, strict=True)
    context: LegalContext
    sources: list[SourceChoice] = Field(default_factory=list, max_length=20)
    scenario: Scenario | None = None
    change_reason: str = Field(min_length=1, max_length=500)

    @field_validator('sources')
    @classmethod
    def unique_sources(cls, value):
        if len({(s.provider, s.record_id) for s in value}) != len(value):
            raise ValueError('중복 근거')
        return value


def scenario_result(data: Scenario):
    with localcontext() as ctx:
        ctx.prec = 128  # 20 operations with four decimal places; preserve exact scenario arithmetic.
        return _scenario_result(data)


def _scenario_result(data: Scenario):
    seen = set()
    value = data.base_far_pct
    ledger = []
    for step in data.steps:
        if step.exclusive_group:
            if step.exclusive_group in seen:
                raise GeometryError('INCENTIVE_EXCLUSIVE', '동일한 상호배타 그룹의 인센티브는 함께 계산할 수 없습니다.')
            seen.add(step.exclusive_group)
        before = value
        if value is not None:
            value = value + step.value if step.operation == 'ADD_PERCENTAGE_POINTS' else value * step.value
            if value > Decimal('1000000000'):
                raise GeometryError('INCENTIVE_RANGE', '시나리오 계산 범위를 초과했습니다.')
        ledger.append({'label': step.label, 'operation': step.operation, 'before': str(before) if before is not None else None,
                       'after': str(value) if value is not None else None})
    uncapped = value
    if value is not None and data.assumed_cap_pct is not None:
        value = min(value, data.assumed_cap_pct)
    return {'status': 'HYPOTHETICAL_ONLY', 'base_far_pct': str(data.base_far_pct) if data.base_far_pct is not None else None,
            'steps': ledger, 'uncapped_far_pct': str(uncapped) if uncapped is not None else None,
            'assumed_cap_pct': str(data.assumed_cap_pct) if data.assumed_cap_pct is not None else None,
            'result_far_pct': str(value) if value is not None else None, 'cap_applied': value != uncapped,
            'legal_limit_changed': False, 'conditions_status': 'UNVERIFIED',
            'unknown_reason': '기본값·상한·인센티브는 사용자 가정이며 법정 적용값이 아님' if value is not None else '기본 용적률 미정. 계산 결과도 미정'}


def extract_candidates(body):
    patterns = [('coverage_pct', r'건폐율[^\n。;]{0,50}?(\d+(?:\.\d+)?)\s*(?:퍼센트|%)', '%'),
                ('far_pct', r'용적률[^\n。;]{0,50}?(\d+(?:\.\d+)?)\s*(?:퍼센트|%)', '%'),
                ('height_m', r'높이[^\n。;]{0,40}?(\d+(?:\.\d+)?)\s*(?:미터|m)(?![A-Za-z])', 'm'),
                ('storeys', r'(\d+)\s*층\s*이하', '층')]
    candidates = []
    for metric, pattern, unit in patterns:
        for match in re.finditer(pattern, body):
            articles = list(re.finditer(r'제\s*\d+\s*조(?:의\s*\d+)?', body[:match.start()]))
            candidates.append({'metric': metric, 'value': match[1], 'unit': unit,
                               'location': articles[-1][0] if articles else '본문 문자 위치 ' + str(match.start()),
                               'excerpt': body[max(0, match.start()-30):match.end()+50], 'status': 'UNVERIFIED_EXTRACTION'})
            if len(candidates) >= 100:
                return candidates
    return candidates


def source_review(detail, context):
    body = detail.pop('body', '')
    candidates = extract_candidates(body)
    effective = detail['effective_on']
    temporal = 'UNKNOWN'
    if effective and context.reference_date:
        temporal = 'FUTURE_EFFECTIVE' if date.fromisoformat(effective) > context.reference_date else 'DATE_REACHED_SCOPE_UNVERIFIED'
    flags = [word for word in ['일부개정', '변경', '정정', '폐지', '경과조치', '적용례', '부칙'] if word in body or word in detail['title']]
    detail.update(candidates=candidates, temporal_status=temporal, history_flags=flags,
                  history_status='CHAIN_NOT_VERIFIED', spatial_status='UNVERIFIED', rule_verification='NOT_IMPLEMENTED_P05',
                  retention='BIBLIOGRAPHY_ONLY', body_persisted=False,
                  unknown_reasons=['고시·법령 간 전체 변경 관계 및 적용례 미확인', '도면·획지와 실제 사업경계 대응 미검증',
                                   '시행일 도달만으로 해당 사업에 적용되지 않음', '숫자 추출은 규칙의 적용값이 아님'])
    from .evidence_hierarchy import role,POLICY as HIERARCHY_POLICY
    detail['planning_role']=role(detail)
    detail['planning_review_role']=detail['planning_role']['role']
    detail['planning_review_policy']=HIERARCHY_POLICY
    return detail


def build_draft(data, project, collector):
    missing = []
    if not data.context.reference_date:
        missing.append('법규 검토 기준일 미정')
    if not data.context.planned_use:
        from .building_uses import effective_use
        context = data.context.model_copy(update={'planned_use': effective_use(project['regulations']['context'].get('planned_use'))})
        data = data.model_copy(update={'context': context})
    if not data.context.approval_route:
        missing.append('일반 신축 인허가 경로 미정 · 대지·규모 확인 후 검토')
    if project['site']['selection_status'] != 'SCOPE_CONFIRMED':
        missing.append('사업범위 확인 전')
    if not project['site']['boundary_is_current'] or project['site']['boundary_status'] != 'GEOMETRY_REVIEWED':
        missing.append('실제 사업경계와 도로·제외 영역 검증 미완료')
    sources, sheets, searches = [], {}, {}
    for choice in data.sources:
        try:
            from .parcel_laws import verify_associations, zone_name
            if choice.provider == 'EUM_ZONE' and not choice.parcel_ids:
                raise ProviderError('LEGAL_PARCEL_SOURCE', '지역지구 근거에는 현재 선택한 필지의 갑지 연결이 필요합니다.', 422)
            evidence = verify_associations(collector, choice, project['site']['selected_parcel_ids'], sheets, searches)
            detail = collector.detail(choice.provider, choice.record_id)
            if choice.provider == 'EUM_ZONE':
                code = choice.record_id.split(':')[1]
                if any(not any(z['code'] == code and zone_name(z['name']) == zone_name(detail['zone_name']) for z in sheets[p]['designations']) for p in choice.parcel_ids):
                    raise ProviderError('LEGAL_PARCEL_SOURCE', '갑지와 규제법령집의 지역지구명이 다릅니다.', 502)
            review = source_review(detail, data.context)
            if evidence:
                review['parcel_evidence'] = evidence
            sources.append(review)
        except ProviderError as exc:
            sources.append({'provider': choice.provider, 'record_id': choice.record_id,
                            'reference': public_url(choice.provider, choice.record_id), 'title': '원문 수집 미완료',
                            'collection_status': 'FETCH_FAILED', 'error_code': exc.code, 'error_message': exc.message,
                            'candidates': [], 'spatial_status': 'UNVERIFIED', 'temporal_status': 'UNKNOWN',
                            'history_status': 'CHAIN_NOT_VERIFIED', 'history_flags': [], 'rule_verification': 'NOT_IMPLEMENTED_P05',
                            'retention': 'BIBLIOGRAPHY_ONLY', 'body_persisted': False})
    if not sources:
        missing.append('선택한 공식 근거 없음')
    from .evidence_hierarchy import priority,district_status
    sources.sort(key=priority)
    for pnu,sheet in sheets.items():
        status=district_status(sheet,[s for s in sources if any(e['pnu']==pnu for e in s.get('parcel_evidence',[]))])
        if status['presence']=='DESIGNATED_ON_CURRENT_SHEET':
            missing.append(f'{pnu} 지구단위계획 지정 확인: 해당 획지 결정조서·지침·계획도·변경 이력의 적용성 검수 필요')
    missing.extend(['용도지역·지구·구역 및 입지 허용 근거 미확정', '별표·고시 도면·전체 변경 이력·경과조치 검수 필요',
                    'P05 검증된 판정 절차 연결 전'])
    matrix = [{'metric': key, 'label': label, 'value': None, 'status': 'UNKNOWN',
               'reason': '원문·시점·사업방식·공간 적용성 및 독립 판정 절차 검증 전',
               'candidate_count': sum(c['metric'] == key for s in sources for c in s['candidates'])} for key, label in METRICS.items()]
    context = data.context.model_dump(mode='json')
    return {'policy_version': POLICY_VERSION, 'status': 'DRAFT_UNKNOWN', 'regulatory_status': 'UNKNOWN',
            'can_generate_suitable_actual_candidate': False, 'context': context, 'business_scope': project['business_scope'],
            'input_fingerprint': fingerprint(project),
            'boundary_version_id': project['site']['boundary_version_id'], 'context_sha256': canonical_hash(context),
            'sources': sources, 'rules': matrix, 'missing': missing, 'change_reason': data.change_reason,
            'scenario_input': data.scenario.model_dump(mode='json') if data.scenario else None,
            'scenario': scenario_result(data.scenario) if data.scenario else None,
            'retention': '원문·첨부·발췌·추출 숫자는 저장하지 않음. 서지·검토 상태·사용자 가정만 저장'}


def persistable_draft(result):
    # Even untrusted request payloads cannot opt into retaining provider content.
    import copy
    snapshot = copy.deepcopy(result)
    allowed = {'provider', 'record_id', 'reference', 'title', 'issued_on', 'effective_on', 'issuer', 'acquired_on',
               'notice_number', 'collection_status', 'attachment_status', 'temporal_status', 'history_status',
               'history_flags', 'spatial_status', 'rule_verification', 'retention', 'body_persisted', 'error_code'}
    allowed.update({'parcel_evidence', 'original_law_status', 'jurisdiction_status'})
    allowed.update({'planning_review_role','planning_review_policy'})
    snapshot['sources'] = [{k: v for k, v in source.items() if k in allowed} for source in result['sources']]
    # Typed acquisition metadata only: never retain provider prose under these keys.
    for original, source in zip(result['sources'], snapshot['sources']):
        if original.get('collection_transport') == 'KOREAN_LAW_MCP' and source.get('provider') in {'LAW','ORDIN'}:
            source['collection_transport']='KOREAN_LAW_MCP'
            version=original.get('upstream_version')
            if isinstance(version,str) and re.fullmatch(r'\d{1,3}\.\d{1,3}\.\d{1,3}',version):source['upstream_version']=version
            completeness=original.get('body_completeness')
            if isinstance(completeness,str) and completeness in {'MCP_ARTICLE_NOT_CERTIFIED_COMPLETE','MCP_OVERVIEW_OR_TOC_ONLY'}:
                source['body_completeness']=completeness
            article=original.get('article')
            if isinstance(article,str) and re.fullmatch(r'제\d{1,4}조(?:의\d{1,3})?',article):source['article']=article
    from .evidence_hierarchy import ROLES,POLICY as HIERARCHY_POLICY
    for source in snapshot['sources']:
        if not isinstance(source.get('planning_review_role'),str) or source.get('planning_review_role') not in dict(ROLES) or source.get('planning_review_policy')!=HIERARCHY_POLICY:
            source.pop('planning_review_role',None);source.pop('planning_review_policy',None)
    evidence_keys = {'pnu', 'sheet_reference', 'acquired_at', 'designation_code', 'method', 'query', 'spatial_status'}
    for source in snapshot['sources']:
        if 'parcel_evidence' in source:
            source['parcel_evidence'] = [{k: v for k, v in item.items() if k in evidence_keys} for item in source['parcel_evidence']]
    return snapshot
