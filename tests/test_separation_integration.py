import copy

from app import trial_layout
from app.evaluation import evaluate
from app.geometry import canonical_hash
from app.layout_search import SearchInput, advance, evaluation_input, initial_state, prepare
from app.separation_bridge import evaluate_layout, fixture_metadata
from app.separation_policy import resolve
from test_trial_layout import setup_trial


def resources(tmp_path,monkeypatch):
    _,project,raw=setup_trial(tmp_path/'integration.db')
    captured={};real_prepare=trial_layout.prepare
    def capture(data,p,versions,boundary,**kw):
        captured.update(data=data,project=p,versions=versions,boundary=boundary)
        return real_prepare(data,p,versions,boundary,**kw)
    monkeypatch.setattr(trial_layout,'prepare',capture)
    trial_layout.preview(trial_layout.TrialLayoutInput(**raw),project)
    return captured


def test_failures_repaired_by_moving_within_same_domain_and_rechecked(tmp_path,monkeypatch):
    r=resources(tmp_path,monkeypatch);p=r['project'];versions=r['versions'];boundary=r['boundary']
    # Independent tiny model: two positions too close, third allows the same two
    # full building profiles to separate. No target unit count or changed rule.
    p['planning_brief']={'id':'owned-brief','sha256':'a'*64,'status':'CONDITIONAL','is_current':True,
                         'effective':{'mix_policy':'UNCONSTRAINED'}}
    vid='trial_test59_pair'
    def at(i,y):return {'id':i,'template_version_id':vid,'x_m':200000.,'y_m':550000.+y,'rotation_deg':0.,'base_elevation_m':0.}
    rows=[at('b1',0),at('b2',10)]
    data=SearchInput(expected_revision=p['revision'],name='Independent spacing repair fixture',data_class='REAL',unit='m',axis_order='xy',
                     template_version_ids=[vid],anchors=[(200000.,550000.),(200000.,550010.),(200000.,550050.)],
                     rotations_deg=[0.],max_buildings=2,seed=42,diversity_distance_m=1.,seed_candidates=[rows],change_reason='독자 작성 수선 시험')
    prepared=prepare(data,p,versions,boundary,transient_trial=True)
    original=copy.deepcopy(rows)
    result=evaluate(evaluation_input(data,p,rows),p,versions,boundary,transient_trial=True)
    check=next(c for c in result['checks'] if c['rule_id']=='SEPARATION_MODEL')
    assert check['status']=='FAIL' and check['details']['legal_status']=='UNKNOWN'
    state=advance(data,initial_state(data,prepared),prepared,p,versions,boundary,1,transient_trial=True)
    assert state['spacing_repairs_proposed']==1
    assert not state['archives']['conditional']
    state=advance(data,state,prepared,p,versions,boundary,1,transient_trial=True)
    assert any(c['building_count']==2 for c in state['archives']['conditional'])
    for c in state['archives']['conditional']:
        assert c['separation_model']['model_status']!='FAIL'
        assert all(x['template_version_id']==vid for x in c['placements'])
    assert rows==original and p['trial_separation_policy']['daylight_height_ratio']==1.


def test_trial_archives_include_checked_spacing_and_source_policy(tmp_path,monkeypatch):
    _,p,raw=setup_trial(tmp_path/'visible.db')
    result=trial_layout.preview(trial_layout.TrialLayoutInput(**raw),p)
    assert result['candidates'] and result['separation_policy']['profile']=='HANAM'
    assert all(row['separation_model']['model_status']!='FAIL' for row in result['candidates'])
    assert all(row['separation_model']['profile_sha256']==result['separation_policy']['sha256'] for row in result['candidates'])
    assert all(row['separation_model']['legal_status']=='UNKNOWN' for row in result['candidates'])


def test_authored_sidewall_metadata_is_bound_to_exact_packet(tmp_path,monkeypatch):
    r=resources(tmp_path,monkeypatch);template=copy.deepcopy(r['versions'][0]['input'])
    assert fixture_metadata(template)
    template['name']='Altered packet does not inherit author declaration'
    assert fixture_metadata(template)=={}
