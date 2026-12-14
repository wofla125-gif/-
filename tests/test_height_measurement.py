import copy
import pytest
from pydantic import ValidationError
from app.height_measurement import HeightPolicy,budget
from app.real_rules import save,RuleSetInput,validate_record
from app.evaluation import evaluate,dependencies
from app.geometry import canonical_hash,GeometryError
from app.design_readiness import inspect
from test_real_connections import real_fixture,rules_input,eval_input


def scenario(tmp_path,cap=15.,base=0.,reference=0.):
    s,p,v,b=real_fixture(tmp_path);d=rules_input(p);d.decisions[0].value=cap
    d.decisions[0].policy.update(proposed_base_elevation_m=base,reference_elevation_m=reference)
    p=save(s,p['id'],d)['project'];request=eval_input(p,v);request.placements[0].base_elevation_m=base
    return s,p,v,b,request


def test_raised_building_fails_cap_despite_small_geometric_extent(tmp_path):
    s,p,v,b,d=scenario(tmp_path,base=10.)
    r=evaluate(d,p,[v],b);h=r['height_measurement_application']
    assert r['display']['buildings'][0]['height_m']==9
    assert h['measured_height_m']==19 and h['model_status']=='FAIL' and r['status']=='FAIL'
    assert next(c for c in r['checks'] if c['rule_id']=='REAL_HEIGHT')['limit']==15


def test_common_vertical_translation_does_not_change_measurement(tmp_path):
    s,p,v,b,d=scenario(tmp_path,base=10.,reference=5.)
    before=evaluate(d,p,[v],b)['height_measurement_application']
    raw=rules_input(p);raw.decisions[0].value=15.;raw.decisions[0].policy.update(proposed_base_elevation_m=110.,reference_elevation_m=105.)
    p=save(s,p['id'],raw)['project'];d=eval_input(p,v);d.placements[0].base_elevation_m=110.
    after=evaluate(d,p,[v],b)['height_measurement_application']
    assert before['measured_height_m']==after['measured_height_m']==14
    assert before['model_status']==after['model_status']=='PASS'


def test_legacy_scalar_is_readable_but_cannot_pass_placed_height(tmp_path):
    s,p,v,b=real_fixture(tmp_path);raw=rules_input(p);raw.decisions[0].policy=None;raw.decisions[0].value=75.
    p=save(s,p['id'],raw)['project'];validate_record(p['real_rules'])
    r=evaluate(eval_input(p,v),p,[v],b);h=r['height_measurement_application']
    assert h['model_status']=='UNKNOWN' and h['measured_height_m'] is None
    preview=inspect(p,[v]);assert preview['height_profiles']['height_measurement']['status']=='DATUM_UNLINKED_ARITHMETIC_ONLY'
    assert preview['height_profiles']['templates'][0]['candidates']


def test_profile_budget_subtracts_base_offset_and_never_invents_negative_capacity(tmp_path):
    s,p,v,b,d=scenario(tmp_path,cap=75.,base=10.)
    r=inspect(p,[v]);assert r['height_budget']['height_limit_m']==65
    assert r['height_profiles']['height_measurement']['available_profile_height_m']==65
    assert all(c['physical_top_height_m']+10<=75 for c in r['height_profiles']['templates'][0]['candidates'])
    raw=rules_input(p);raw.decisions[0].policy['proposed_base_elevation_m']=90.;raw.decisions[0].value=75.
    p=save(s,p['id'],raw)['project'];r=inspect(p,[v])
    assert r['height_profiles']['status']=='HEIGHT_BUDGET_BELOW_BASE' and not r['height_profiles']['templates']


@pytest.mark.parametrize('field,value',[('ground_model','SLOPED'),('all_parts_included',False),('reference_elevation_m',float('nan')),('datum_review','')])
def test_unsupported_height_policies_rejected(tmp_path,field,value):
    s,p,v,b=real_fixture(tmp_path);d=rules_input(p);d.decisions[0].policy[field]=value
    with pytest.raises(GeometryError):save(s,p['id'],d)


def test_actual_placement_is_measured_not_proposed_base(tmp_path):
    s,p,v,b,d=scenario(tmp_path,base=0.)
    d.placements[0].base_elevation_m=100.
    assert evaluate(d,p,[v],b)['height_measurement_application']['measured_height_m']==109
    assert 'height_measurement_version' in dependencies(p)


def test_height_policy_archive_roundtrip_is_historical(tmp_path):
    from app.export_store import ExportStore,ResumeInput
    folder=tmp_path/'source';folder.mkdir();s,p,v,b,d=scenario(folder)
    archive=ExportStore(s.path).resume_archive(p['id']);dst=ExportStore(tmp_path/'restored.db')
    dst.restore_archive(ResumeInput(archive=archive,expected_data_class='REAL'))
    assert not dst.get(p['id']).get('real_rules')
    import json
    with dst.connect() as db:saved=json.loads(db.execute('SELECT body FROM real_rule_versions WHERE id=?',(p['real_rules']['id'],)).fetchone()[0])
    assert saved==p['real_rules']
