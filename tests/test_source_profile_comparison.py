from copy import deepcopy
from app.source_profile_comparison import attach_comparisons
from app.height_budget import scenarios
from tests.test_height_profiles import configured


def dossier():
    return {'scenarios':[{'id':'before','values':{'height_limit_m':37.,'storeys_limit':9},'calculation':scenarios(37,8)}]}


def test_registered_profiles_use_dated_limit_without_modifying_owner_versions(tmp_path):
    store,project,version,_=configured(tmp_path,roof=True,height=75.)
    bundle=dossier();before=deepcopy(store.template_versions(project['id']))
    attach_comparisons(project,bundle,store)
    result=bundle['scenarios'][0]['floor_profile_comparison'];template,=result['registered']['templates']
    assert result['test_examples'] is None and not result['layout_calculation_enabled']
    assert template['roof_plan_available'] and template['models']==12
    assert template['body_storeys']==[8] and min(template['body_unit_counts'])>0
    assert {r['source_row_number'] for r in template['variants']}==set(range(1,13))
    assert all(v['roof_plan_id']=='ROOF' and sum(v['units_by_type'].values())==v['body_units'] for v in template['variants'])
    assert store.template_versions(project['id'])==before


def test_empty_real_library_exposes_separate_trial_examples_only(tmp_path):
    store,project,_,_=configured(tmp_path,roof=False)
    project=deepcopy(project);project['library']['selected_version_ids']=[];original=deepcopy(project)
    bundle=dossier();attach_comparisons(project,bundle,store)
    result=bundle['scenarios'][0]['floor_profile_comparison']
    assert result['registered']['templates']==[] and result['selected_count']==0
    assert result['example_class']=='SYNTHETIC_TEST' and not result['persistable'] and not result['layout_calculation_enabled']
    assert len(result['test_examples']['templates'])==3 and any(t['models'] for t in result['test_examples']['templates'])
    assert project==original


def test_source_variant_stays_paired_with_its_units_and_floor_plans(tmp_path):
    store,project,_,_=configured(tmp_path,roof=False)
    project['library']['selected_version_ids']=[]
    cap=47.5
    bundle={'scenarios':[{'values':{'height_limit_m':cap,'storeys_limit':27},'calculation':scenarios(cap,26)}]}
    attach_comparisons(project,bundle,store)
    case=bundle['scenarios'][0]
    pair=next(t for t in case['floor_profile_comparison']['test_examples']['templates'] if t['template_id']=='trial_test59_pair')
    assert {(v['body_storeys'],v['body_units']) for v in pair['variants']}=={(14,26),(15,28)}
    for v in pair['variants']:
        source=case['calculation']['rows'][v['source_row_number']-1]
        assert v['body_storeys']==source['body_storeys'] and v['lower_heights_m']==source['lower_storey_heights_m']
        assert v['roof_plan_id'] is None and v['typical_plan_id'] and v['lower_plan_ids']


def test_mixed_trial_uses_its_registered_three_unit_top_storey(tmp_path):
    store,project,_,_=configured(tmp_path)
    project['library']['selected_version_ids']=[]
    case={'values':{'height_limit_m':112,'storeys_limit':30},'calculation':scenarios(112,29)}
    attach_comparisons(project,{'scenarios':[case]},store)
    mixed=next(t for t in case['floor_profile_comparison']['test_examples']['templates'] if t['template_id']=='trial_test_mix_top')
    assert len(mixed['variants'])==12
    for variant in mixed['variants']:
        assert variant['upper_plan_ids']==['TOP'] and variant['units_by_type']=={'59':56,'84':55}
        assert variant['body_units']==111 and variant['body_storeys']==29
        assert len(variant['lower_plan_ids'])+variant['typical_count']+1==29
        three,four=variant['repeated_buildings']
        assert three['units']==333 and four['units_by_type']=={'59':224,'84':220}
        assert three['body_projection_sum_m2']==round(3*463.80,2)
        assert four['body_floor_outline_sum_m2']==round(4*29*463.80,2)
    pair=next(t for t in case['floor_profile_comparison']['test_examples']['templates'] if t['template_id']=='trial_test59_pair')
    assert pair['variants'][0]['rotations_from_drawing_north']=={'PASS':[0,90,270],'FAIL':[180],'UNKNOWN':[]}
