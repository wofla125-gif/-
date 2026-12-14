"""Common conditional policy adapter for trial generation and independent P05."""
import json
from collections import OrderedDict
from pathlib import Path

from .building_separation import (SeparationPolicy, prepare_building,
                                  evaluate_building_separation, evaluate_prepared_pair)
from .geometry import canonical_hash, GeometryError

BUILDING_CACHE_CAPACITY=1200
PAIR_CACHE_CAPACITY=6000
GENERATION_LIMITS={'candidate_positions':400,'pair_checks':2000}
_MISSING=object()


class GenerationBudgetReached(RuntimeError):
    """Yield a partial generator result; never a legal pass or success stop."""


def _stats(prepared):
    return prepared.setdefault('_separation_generation_stats',{key:0 for key in (
        'candidate_positions','pair_checks','exact_pair_checks','broadphase_skips','pair_cache_hits',
        'building_preparations','building_cache_hits','row_seed_calls','row_seed_retained_buildings',
        'row_seed_budget_pauses','repair_calls','repair_retained_buildings','repair_budget_pauses','budget_pauses')})


def _increment(stats,key,amount=1):
    stats[key]=stats.get(key,0)+amount


def generation_budget(prepared,kind='ROW_SEED'):
    requested=prepared.get('_separation_generation_limits',{})
    limits={}
    for key,default in GENERATION_LIMITS.items():
        value=requested.get(key,default)
        limits[key]=min(default,value) if isinstance(value,int) and not isinstance(value,bool) and value>=0 else default
    return {'kind':kind,'limits':limits,'candidate_positions':0,'pair_checks':0,
            'exact_pair_checks':0,'broadphase_skips':0,'pair_cache_hits':0,
            'building_preparations':0,'reason':None}


def consume_budget(prepared,budget,key):
    if budget[key]>=budget['limits'][key]:
        budget['reason']=key.upper()+'_LIMIT'
        raise GenerationBudgetReached(budget['reason'])
    budget[key]+=1
    _increment(_stats(prepared),key)


def record_generation(prepared,budget,retained,requested):
    stats=_stats(prepared)
    kind='row_seed' if budget['kind']=='ROW_SEED' else 'repair'
    _increment(stats,kind+'_calls')
    _increment(stats,kind+'_retained_buildings',retained)
    if budget['reason']:
        _increment(stats,'budget_pauses')
        _increment(stats,kind+'_budget_pauses')
    row={k:budget[k] for k in ('kind','limits','candidate_positions','pair_checks','exact_pair_checks',
                              'broadphase_skips','pair_cache_hits','building_preparations','reason')}
    status=('PAUSED_RESOURCE' if budget['reason'] else 'ROW_GENERATED' if kind=='row_seed'
            else 'REPAIR_PROPOSED' if retained else 'REPAIR_NOT_FOUND')
    row.update(status=status,
               retained_buildings=retained,requested_buildings=requested,
               legal_status='UNKNOWN',success_claim=False)
    prepared['_separation_row_diagnostics' if kind=='row_seed' else '_separation_repair_diagnostics']=row


def _lru_get(cache,key):
    if key not in cache:return _MISSING
    value=cache.pop(key);cache[key]=value
    return value


def _lru_put(cache,key,value,capacity):
    cache.pop(key,None);cache[key]=value
    while len(cache)>capacity:cache.pop(next(iter(cache)))


def _placement_key(p,row):
    return (row['id'],row['sha256'],p.get('id'),p['x_m'],p['y_m'],p.get('rotation_deg',0),p.get('base_elevation_m',0))


def engine_policy(profile):
    if canonical_hash({k:v for k,v in profile.items() if k!='sha256'})!=profile.get('sha256'):
        raise GeometryError('SEPARATION_POLICY_HASH','인동거리 검토 정책의 버전을 확인할 수 없습니다.',409)
    active=profile['daylight_height_ratio'] is not None
    return SeparationPolicy(daylight_height_ratio=profile['daylight_height_ratio'],profile=profile['profile'],
                            no_daylight_to_side_m=8. if active else None,side_to_side_m=4. if active else None,
                            legal_scope_verified=False,relative_ground_verified=False,
                            as_of=profile['reference_date'],source_reference=profile['sources'][0]['reference'])


def fixture_metadata(template):
    rows=json.loads((Path(__file__).parent/'static/test-library/separation-metadata.json').read_text(encoding='utf-8'))
    row=rows.get(template.get('template_key'))
    return row['wall_metadata'] if row and canonical_hash(template)==row['normalized_input_sha256'] else {}


def building(placement, versions, *, cache=None, template_cache=None, stats=None, budget=None):
    p=placement.model_dump(mode='json') if hasattr(placement,'model_dump') else placement
    row=next(v for v in versions if v['id']==p['template_version_id'])
    key=_placement_key(p,row)
    cached=_lru_get(cache,key) if cache is not None else _MISSING
    if cached is not _MISSING:
        if stats is not None:_increment(stats,'building_cache_hits')
        return cached
    metadata_key=(row['id'],row['sha256'])
    metadata=template_cache.get(metadata_key,_MISSING) if template_cache is not None else _MISSING
    if metadata is _MISSING:
        metadata=fixture_metadata(row['input'])
        if template_cache is not None:_lru_put(template_cache,metadata_key,metadata,12)
    result=prepare_building({'id':p['id'],'template':row['input'],'placement':p,
                             'wall_metadata':metadata,'height_reference_verified':False})
    if stats is not None:_increment(stats,'building_preparations')
    if budget is not None:budget['building_preparations']+=1
    if cache is not None:
        _lru_put(cache,key,result,BUILDING_CACHE_CAPACITY)
    return result


def evaluate_layout(placements, versions, profile):
    policy=engine_policy(profile)
    result=evaluate_building_separation([building(p,versions) for p in placements],policy)
    checks=result['checks']
    # Preserve full counts, expose bounded diagnostic rows and measured witnesses.
    ordered=sorted(checks,key=lambda c:(c.get('model_status')!='FAIL',c.get('required_distance_m',0) or 0),reverse=False)
    return {'version':result['version'],'profile_sha256':profile['sha256'],'profile':profile['profile'],
            'mode':'CONDITIONAL_GENERAL_CASE','model_status':result['model_status'],'legal_status':'UNKNOWN',
            'check_count':len(checks),'checks':ordered[:24],'omitted_check_count':max(0,len(checks)-24),
            'unresolved_reasons':result['unresolved_reasons'],
            'unresolved_exceptions':result['unresolved_exceptions']}


def pair_fails(proposal, existing, prepared, *, budget=None):
    profile=prepared.get('trial_separation_profile')
    if not profile or profile['daylight_height_ratio'] is None:return False
    policy=engine_policy(profile)
    if not existing:return False
    cache=prepared.setdefault('_separation_cache',OrderedDict())
    pair_cache=prepared.setdefault('_separation_pair_cache',OrderedDict())
    template_cache=prepared.setdefault('_separation_template_cache',OrderedDict())
    stats=_stats(prepared)
    # Generator's provisional ids are 'pending'; give each position a unique id.
    def provisional(p):return {**p,'id':'position_'+canonical_hash({k:v for k,v in p.items() if k!='id'})[:20]}
    versions=[b['row'] for b in prepared['bank'].values()]
    candidate_input=provisional(proposal)
    candidate=building(candidate_input,versions,cache=cache,template_cache=template_cache,stats=stats,budget=budget)
    by_id={row['id']:row for row in versions}
    candidate_key=_placement_key(candidate_input,by_id[candidate_input['template_version_id']])
    for old in existing:
        if budget is not None:consume_budget(prepared,budget,'pair_checks')
        else:_increment(stats,'pair_checks')
        old_input=provisional(old)
        other_key=_placement_key(old_input,by_id[old_input['template_version_id']])
        pair_key=(profile['sha256'],tuple(sorted((candidate_key,other_key))))
        result=_lru_get(pair_cache,pair_key)
        if result is not _MISSING:
            _increment(stats,'pair_cache_hits')
            if budget is not None:budget['pair_cache_hits']+=1
            if result:return True
            continue
        other=building(old_input,versions,cache=cache,template_cache=template_cache,stats=stats,budget=budget)
        # Every supported directed normal/side distance is at least the
        # Euclidean footprint gap. This only avoids generator work: independent
        # P05 still reopens raw inputs and evaluates every retained candidate.
        max_height=max((wall.top_m-b.height_reference_elevation_m
                        for b in (candidate,other) for wall in b.walls),default=0.)
        maximum=max(0.,max_height*policy.daylight_height_ratio,
                    policy.no_daylight_to_side_m or 0.,policy.side_to_side_m or 0.)
        far=(not candidate.footprint.is_empty and not other.footprint.is_empty
             and not candidate.footprint.intersects(other.footprint)
             and candidate.footprint.distance(other.footprint)>=maximum)
        if far:
            result=False
            _increment(stats,'broadphase_skips')
            if budget is not None:budget['broadphase_skips']+=1
        else:
            _increment(stats,'exact_pair_checks')
            if budget is not None:budget['exact_pair_checks']+=1
            result=evaluate_prepared_pair(candidate,other,policy,include_checks=False,stop_on_failure=True)['model_status']=='FAIL'
        _lru_put(pair_cache,pair_key,result,PAIR_CACHE_CAPACITY)
        if result:return True
    return False


def repair_candidate(placements, diagnostic, prepared):
    """Move the obstructing building to a nearby existing permitted anchor.

    No rule/height/floor changes and no unchecked promotion: P05 must inspect
    the proposal next. Failure to find a sampled repair is not infeasibility.
    """
    failure=next((c for c in diagnostic['checks'] if c.get('model_status')=='FAIL' and c.get('geometry_witness')
                  and c.get('required_distance_m') is not None),None)
    if not failure:return None
    # Pair API names are explicit source/target ids; never infer from ordering.
    target=failure.get('target_building_id')
    index=next((i for i,p in enumerate(placements) if p['id']==target),None)
    if index is None:return None
    a,b=failure['geometry_witness']['coordinates'];dx,dy=b[0]-a[0],b[1]-a[1]
    distance=(dx*dx+dy*dy)**.5
    if distance<1e-8:return None
    deficit=max(0,failure['required_distance_m']-failure['measured_distance_m'])+.01
    old=placements[index];desired=(old['x_m']+dx/distance*deficit,old['y_m']+dy/distance*deficit)
    occupied={(p['x_m'],p['y_m']) for p in placements}
    anchors=sorted((p for p in prepared['anchors'] if p not in occupied),key=lambda p:(p[0]-desired[0])**2+(p[1]-desired[1])**2)
    from .layout_search import envelope
    budget=generation_budget(prepared,'REPAIR')
    try:
        for pos in anchors[:12]:
            consume_budget(prepared,budget,'candidate_positions')
            proposed={**old,'x_m':pos[0],'y_m':pos[1]};others=[p for i,p in enumerate(placements) if i!=index]
            g=envelope(proposed,prepared)
            if not prepared['site'].covers(g) or any(g.intersects(envelope(p,prepared)) for p in others):continue
            if pair_fails(proposed,others,prepared,budget=budget):continue
            record_generation(prepared,budget,len(placements),len(placements))
            return [proposed if i==index else dict(p) for i,p in enumerate(placements)]
    except GenerationBudgetReached:
        pass
    record_generation(prepared,budget,0,len(placements))
    return None
