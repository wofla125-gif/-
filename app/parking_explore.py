"""Finite, pageable alternatives for one immutable parking context.

This generator proposes row offsets/counts. P08 independently checks every stall,
and the user must explicitly reinspect/save a choice. No ground mutation or proof
of a global optimum is implied by exhausting this finite domain.
"""
from collections import Counter
from typing import Annotated

from pydantic import Field, field_validator

from .geometry import canonical_hash, GeometryError
from .parking_models import GenerateInput
from .parking_generate import generate
from .parking import evaluate_parking

POLICY = 'parking-alternatives-1'
Offset = Annotated[float, Field(ge=-20, le=20, allow_inf_nan=False)]
Delta = Annotated[int, Field(ge=-5, le=5, strict=True)]


class DomainInput(GenerateInput):
    x_offsets_m: list[Offset] = Field(min_length=1, max_length=5)
    count_deltas: list[Delta] = Field(min_length=1, max_length=5)
    @field_validator('x_offsets_m', 'count_deltas')
    @classmethod
    def choices(cls, value):
        if len(value) != len(set(value)) or 0 not in value:
            raise ValueError('중복 없이 원안(0)을 포함하는 유한 범위를 입력하세요.')
        return value


class ExploreInput(DomainInput):
    cursor: int = Field(default=0, ge=0, le=25, strict=True)
    limit: int = Field(default=2, ge=1, le=3, strict=True)
    expected_domain_sha256: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$')


def domain_for(context, data):
    return {'policy': POLICY, 'context_id': data.context_id, 'context_sha256': data.context_sha256,
            'selected_layout': context['selected_layout'], 'rows': [r.model_dump(mode='json') for r in data.rows],
            'x_offsets_m': [0.] + sorted(float(x) for x in data.x_offsets_m if x!=0),
            'count_deltas': [0] + sorted(x for x in data.count_deltas if x!=0)}


def variant_for(domain, index):
    pairs = [(x,n) for x in domain['x_offsets_m'] for n in domain['count_deltas']]
    offset, delta = pairs[index]
    rows=[]
    for source in domain['rows']:
        row=dict(source,x_start_m=source['x_start_m']+offset,count=source['count']+delta)
        row['accessible_indices']=[i for i in row['accessible_indices'] if i<row['count']]
        row['ev_indices']=[i for i in row['ev_indices'] if i<row['count']]
        rows.append(row)
    return {'index':index,'offset_m':offset,'count_delta':delta,'rows':rows}


def summarize(evaluation):
    ledger = evaluation['ledger']
    failures = Counter(c['rule_id'] for stall in evaluation['stalls'] for c in stall['checks'] if c['status']=='FAIL')
    unknowns = Counter(c['rule_id'] for stall in evaluation['stalls'] for c in stall['checks'] if c['status']=='UNKNOWN')
    failures.update('RAMP:'+reason for ramp in evaluation['ramps'] for reason in ramp['reasons'])
    quota_shortage = sum(max(0,q['required']-q['provided']) for q in ledger['quotas'] if q['required'] is not None and q['provided'] is not None)
    classification = ('EXCLUDED_RAMP_FAILURE' if evaluation['status']=='FAIL' else
                      'MODEL_REQUIREMENTS_MET' if ledger['test_requirement_status']=='PASS' else
                      'REVIEW_REQUIRED' if ledger['test_requirement_status']=='UNKNOWN' else 'PARTIAL_SUPPLY')
    return {'classification': classification, 'ledger': ledger, 'failed_by_rule': dict(failures),
            'unknown_by_rule': dict(unknowns), 'quota_shortage': quota_shortage,
            'evaluation_sha256': canonical_hash(evaluation), 'statutory_status': 'UNKNOWN',
            'structural_safety_status': 'NOT_EVALUATED'}


def rank(row):
    if row['status'] != 'EVALUATED':
        return (4,0,0,0,0,row['index'])
    s=row['summary']; l=s['ledger']
    category={'MODEL_REQUIREMENTS_MET':0,'PARTIAL_SUPPLY':1,'REVIEW_REQUIRED':2,'EXCLUDED_RAMP_FAILURE':3}[s['classification']]
    return (category, s['quota_shortage'], l['test_shortage'] if l['test_shortage'] is not None else 0,
            -l['model_verified_stall_count'], l['excluded_fail_count']+l['excluded_unknown_count'], row['index'])


def explore(store, pid, data):
    context, selection = store._context(pid, data.context_id, data.context_sha256)
    domain = domain_for(context, data)
    digest = canonical_hash(domain)
    if data.expected_domain_sha256 and data.expected_domain_sha256 != digest:
        raise GeometryError('PARKING_DOMAIN_CHANGED', '주차 비교의 입력 범위가 바뀌었습니다. 처음부터 다시 비교하세요.',409)
    pairs = [(x,n) for x in domain['x_offsets_m'] for n in domain['count_deltas']]
    if data.cursor >= len(pairs):
        raise GeometryError('PARKING_CURSOR', '현재 주차 비교 범위의 다음 위치를 확인하세요.')
    results=[]
    for index in range(data.cursor, min(len(pairs), data.cursor+data.limit)):
        item=variant_for(domain,index)
        raw=item['rows']
        try:
            request=GenerateInput(context_id=data.context_id,context_sha256=data.context_sha256,rows=raw)
            candidate=generate(context,request)
            evaluation=evaluate_parking(context,candidate,selection)
            item.update(status='EVALUATED',summary=summarize(evaluation),candidate_sha256=canonical_hash(candidate.model_dump(mode='json')))
        except (GeometryError, ValueError) as exc:
            item.update(status='EXCLUDED_INPUT',code=exc.code if isinstance(exc,GeometryError) else 'ROW_DOMAIN',
                        reason=exc.message if isinstance(exc,GeometryError) else '행별 구획수·종류·전체 구획 예산의 유한 범위를 벗어난 대안')
        results.append(item)
    next_cursor=data.cursor+len(results)
    # Recheck dependencies after expensive computation; do not return a current-looking obsolete batch.
    store._context(pid,data.context_id,data.context_sha256)
    best=min((r for r in results if r['status']=='EVALUATED' and r['summary']['classification']!='EXCLUDED_RAMP_FAILURE'),key=rank,default=None)
    return {'policy':POLICY,'domain':domain,'domain_sha256':digest,'results':results,
            'total_variants':len(pairs),'next_cursor':next_cursor if next_cursor<len(pairs) else None,
            'domain_exhausted':next_cursor==len(pairs),'best_in_batch_index':best['index'] if best else None,
            'scope':'이번 유한 주차열 대안 비교. 원안·고정 지상·차로·램프·보행·구조 예약·치수·주차 의무는 유지함',
            'global_optimality_proven':False,'ground_layout_mutated':False,'actual_valid_capacity':None}
