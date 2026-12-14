"""Generation-only pruning/cache/budget checks on owned synthetic geometry."""
import copy
import random
from types import SimpleNamespace

import pytest
from shapely.geometry import box, shape

from app import separation_bridge as bridge
from app.building_separation import evaluate_prepared_pair
from app.geometry import canonical_hash
from app.layout_search import row_seed
from test_building_separation import building as owned_building, plan


def profile(ratio=1.):
    raw={'profile':'OWNED_CONDITIONAL','daylight_height_ratio':ratio,'reference_date':'2026-10-29',
         'sources':[{'reference':'owned-synthetic-policy'}]}
    return {**raw,'sha256':canonical_hash(raw)}


def resources(*,anchors=None,max_buildings=10):
    raw=owned_building(plans=[plan(side_roles=True)])['template']
    raw['template_key']='owned-budget'
    version={'id':'owned','sha256':canonical_hash(raw),'input':raw}
    prepared={'trial_separation_profile':profile(),'bank':{'owned':{
        'row':version,'counts':{'59':3,'84':7},'units':10,
        'local':shape(raw['plans'][0]['outline']),'reference':(0.,0.)}},
        'anchors':anchors or [(float(x),0.) for x in range(0,200,10)],'options':[('owned',0.)],
        'site':box(-1.,-1.,501.,501.),'buildable':None,'reserved':[],'rules':{}}
    return SimpleNamespace(max_buildings=max_buildings,base_elevation_m=0.),prepared,version


def at(x=0.,y=0.,angle=0.,ident='pending'):
    return {'id':ident,'template_version_id':'owned','x_m':x,'y_m':y,
            'rotation_deg':angle,'base_elevation_m':0.}


@pytest.mark.parametrize('proposal',[
    at(y=20.),at(x=12.),at(x=9.),at(y=39.9999992),
    at(y=40.),at(x=100.,y=100.),at(x=80.,y=80.,angle=37.),
])
def test_broadphase_never_hides_known_exact_failure(proposal):
    _,prepared,version=resources()
    existing=at(ident='existing')
    first=bridge.building({**proposal,'id':'candidate'},[version])
    second=bridge.building(existing,[version])
    exact=evaluate_prepared_pair(first,second,bridge.engine_policy(prepared['trial_separation_profile']),
                                 include_checks=False,stop_on_failure=True)['model_status']=='FAIL'
    assert bridge.pair_fails(proposal,[existing],prepared) is exact
    if exact:
        assert prepared['_separation_generation_stats']['broadphase_skips']==0
    else:
        assert prepared['_separation_generation_stats'].get('broadphase_skips',0)==1


def test_pair_result_lru_reuses_symmetric_pair_and_separates_profiles(monkeypatch):
    _,prepared,_=resources()
    real=bridge.evaluate_prepared_pair;calls=[]
    def counted(*args,**kwargs):
        calls.append(1)
        return real(*args,**kwargs)
    monkeypatch.setattr(bridge,'evaluate_prepared_pair',counted)
    first,second=at(),at(y=30.)
    assert bridge.pair_fails(second,[first],prepared)
    assert bridge.pair_fails(first,[second],prepared)
    assert len(calls)==1
    assert prepared['_separation_generation_stats']['pair_cache_hits']==1
    prepared['trial_separation_profile']=profile(.5)
    assert bridge.pair_fails(second,[first],prepared) is False
    assert len(prepared['_separation_pair_cache'])==2


def test_building_lru_evicts_oldest_without_clearing_hot_entries(monkeypatch):
    _,_,version=resources()
    cache={};templates={};stats={};calls=[]
    real=bridge.prepare_building
    def counted(*args,**kwargs):
        calls.append(1)
        return real(*args,**kwargs)
    monkeypatch.setattr(bridge,'prepare_building',counted)
    monkeypatch.setattr(bridge,'BUILDING_CACHE_CAPACITY',2)
    def get(x):return bridge.building(at(x=x),[version],cache=cache,template_cache=templates,stats=stats)
    hot=get(0.);get(10.)
    assert get(0.) is hot
    get(20.)
    assert get(0.) is hot
    get(10.)
    assert len(cache)==2 and len(calls)==4
    assert stats['building_cache_hits']==2 and stats['building_preparations']==4


def test_template_author_metadata_rechecked_once_per_scoped_template_cache(monkeypatch):
    _,prepared,_=resources();calls=[]
    def metadata(raw):calls.append(raw['template_key']);return {}
    monkeypatch.setattr(bridge,'fixture_metadata',metadata)
    bridge.pair_fails(at(y=20.),[at()],prepared)
    bridge.pair_fails(at(y=30.),[at()],prepared)
    assert calls==['owned-budget']


def test_pair_lru_stays_bounded(monkeypatch):
    _,prepared,_=resources()
    monkeypatch.setattr(bridge,'PAIR_CACHE_CAPACITY',2)
    for x in (100.,200.,300.,400.):
        assert bridge.pair_fails(at(x=x),[at()],prepared) is False
    assert len(prepared['_separation_pair_cache'])==2
    assert prepared['_separation_generation_stats']['broadphase_skips']==4


def test_trial_position_budget_returns_checked_partial_and_retained_counts():
    data,prepared,version=resources()
    prepared['_separation_generation_limits']={'candidate_positions':4,'pair_checks':2000}
    rows=row_seed(data,prepared,random.Random(1))
    diag=prepared['_separation_row_diagnostics']
    assert rows and len(rows)<data.max_buildings
    assert diag['candidate_positions']==4 and diag['retained_buildings']==len(rows)
    assert diag['requested_buildings']==data.max_buildings
    assert diag['status']=='PAUSED_RESOURCE' and diag['reason']=='CANDIDATE_POSITIONS_LIMIT'
    assert diag['success_claim'] is False and diag['legal_status']=='UNKNOWN'
    assert prepared['_separation_generation_stats']['row_seed_budget_pauses']==1
    assert bridge.evaluate_layout([{**p,'id':str(i)} for i,p in enumerate(rows)],[version],
                                  prepared['trial_separation_profile'])['model_status']!='FAIL'


def test_empty_trial_budget_has_no_unchecked_fallback():
    data,prepared,_=resources()
    prepared['_separation_generation_limits']={'candidate_positions':0}
    assert row_seed(data,prepared,random.Random(1))==[]
    diag=prepared['_separation_row_diagnostics']
    assert diag['retained_buildings']==0 and diag['status']=='PAUSED_RESOURCE'
    assert diag['candidate_positions']==diag['pair_checks']==0


def test_trial_pair_budget_retains_only_already_checked_buildings():
    data,prepared,_=resources(anchors=[(0.,0.),(20.,0.),(40.,0.)],max_buildings=3)
    prepared['_separation_generation_limits']={'candidate_positions':20,'pair_checks':0}
    rows=row_seed(data,prepared,random.Random(1))
    diag=prepared['_separation_row_diagnostics']
    assert len(rows)==diag['retained_buildings']==1
    assert diag['pair_checks']==0 and diag['reason']=='PAIR_CHECKS_LIMIT'
    assert diag['status']=='PAUSED_RESOURCE' and diag['success_claim'] is False


def test_ordinary_row_generation_does_not_acquire_trial_budget():
    data,prepared,_=resources(anchors=[(0.,0.),(20.,0.),(40.,0.)],max_buildings=3)
    prepared.pop('trial_separation_profile')
    prepared['_separation_generation_limits']={'candidate_positions':0,'pair_checks':0}
    assert len(row_seed(data,prepared,random.Random(1)))==3
    assert '_separation_row_diagnostics' not in prepared


def test_repair_budget_yields_none_without_changing_original_candidate():
    _,prepared,_=resources(anchors=[(0.,0.),(20.,0.),(40.,0.)])
    rows=[at(ident='a'),at(x=12.,ident='b')];before=copy.deepcopy(rows)
    diagnostic={'checks':[{'model_status':'FAIL','target_building_id':'b','required_distance_m':4.,
                            'measured_distance_m':2.,'geometry_witness':{'coordinates':[[10.,0.],[12.,0.]]}}]}
    prepared['_separation_generation_limits']={'candidate_positions':20,'pair_checks':0}
    assert bridge.repair_candidate(rows,diagnostic,prepared) is None
    assert rows==before
    diag=prepared['_separation_repair_diagnostics']
    assert diag['status']=='PAUSED_RESOURCE' and diag['retained_buildings']==0
    assert diag['reason']=='PAIR_CHECKS_LIMIT' and diag['success_claim'] is False
    assert prepared['_separation_generation_stats']['repair_budget_pauses']==1


def test_cached_and_uncached_same_inputs_have_identical_conditional_disposition():
    data,first,version=resources(anchors=[(0.,0.),(20.,0.),(40.,0.),(0.,40.)],max_buildings=3)
    data2,second,_=resources(anchors=list(first['anchors']),max_buildings=3)
    # Warm every pair without changing generator input or random state.
    for x,y in first['anchors']:
        bridge.pair_fails(at(x=x,y=y),[at()],first)
    a=row_seed(data,first,random.Random(123))
    b=row_seed(data2,second,random.Random(123))
    assert a==b
    checked=bridge.evaluate_layout([{**p,'id':str(i)} for i,p in enumerate(a)],[version],first['trial_separation_profile'])
    assert checked['model_status']!='FAIL' and checked['legal_status']=='UNKNOWN'
