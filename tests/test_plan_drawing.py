import copy
import json
from pathlib import Path
import pytest
from shapely import affinity
from shapely.geometry import shape
from app.geometry import canonical_hash
from app.trial_layout import TrialLayoutInput, preview
from test_trial_layout import setup_trial


@pytest.fixture(scope='module')
def drawing_result(tmp_path_factory):
    _,project,raw=setup_trial(tmp_path_factory.mktemp('drawing')/'drawing.db')
    before=copy.deepcopy(project)
    result=preview(TrialLayoutInput(**raw),project)
    assert project==before and result['candidates']
    return result


def test_drawing_has_real_registered_components_not_rectangular_substitutes(drawing_result):
    result=drawing_result
    root=Path(__file__).resolve().parents[1]/'app/static/test-library'
    for candidate in result['candidates']:
        drawing=candidate['plan_view']
        assert canonical_hash({k:v for k,v in drawing.items() if k!='sha256'})==drawing['sha256']
        for row in drawing['buildings']:
            placement=next(p for p in candidate['placements'] if p['id']==row['id'])
            packet=json.loads((root/(placement['template_version_id'].removeprefix('trial_')+'.json')).read_text(encoding='utf-8'))
            ref=packet['reference_point']
            assert row['storeys']==len(packet['floors'])
            assert sorted(n for p in row['plans'] for n in p['floor_nos'])==sorted(f['floor_no'] for f in packet['floors'])
            for displayed in row['plans']:
                source=next(p for p in packet['plans'] if p['id']==displayed['id'])
                elements=source['units']+source['cores']+source['parts']
                for core in source['cores']:
                    if core.get('stairs'):elements.append({'id':core['id']+'/stairs','geometry':core['stairs']})
                    elements.extend({'id':core['id']+'/elevator/'+str(i),'geometry':g} for i,g in enumerate(core.get('elevators',[])))
                assert len(displayed['components'])==len(elements)
                for item in displayed['components']:
                    original=next(x for x in elements if x['id']==item['id'])
                    g=affinity.rotate(shape(original['geometry']),placement['rotation_deg'],origin=tuple(ref))
                    g=affinity.translate(g,placement['x_m']-ref[0],placement['y_m']-ref[1])
                    assert shape(item['geometry']).equals_exact(g,1e-7)


def test_metrics_are_common_engine_geometry_not_regulatory_ratios(drawing_result):
    for candidate in drawing_result['candidates']:
        d=candidate['plan_view'];m=d['metrics'];area=shape(d['site']).area
        assert m['building_count']==candidate['building_count'] and m['total_units']==candidate['total_units']
        assert sum(b['total_units'] for b in d['buildings'])==candidate['total_units']
        assert m['model_site_area_m2']==pytest.approx(area)
        assert m['model_footprint_coverage_pct']==pytest.approx(candidate['footprint_m2']/area*100)
        outline_sum=sum(shape(p['outline']).area*len(p['floor_nos']) for b in d['buildings'] for p in b['plans'])
        assert m['model_floor_outline_ratio_pct']==pytest.approx(outline_sum/area*100)
        assert m['regulatory_coverage_pct'] is m['regulatory_far_pct'] is m['parking_supply'] is None
        assert d['buildable'] is None and d['legal_status']=='UNKNOWN'


def test_separation_visuals_are_distinct_from_verified_measurements(drawing_result):
    for c in drawing_result['candidates']:
        d=c['plan_view'];ratio=drawing_result['separation_policy']['daylight_height_ratio']
        assert d['separation_zones']
        assert all(z['kind']=='DAYLIGHT_SELF_HEIGHT' and z['required_distance_m']==pytest.approx(z['height_m']*ratio)
                   and z['legal_status']=='UNKNOWN' for z in d['separation_zones'])
        assert d['measurements']==[r for r in c['separation_model']['checks'] if r.get('geometry_witness')]
        assert d['measurement_omitted_count']==c['separation_model']['omitted_check_count']
        assert all(any(n in p['floor_nos'] for p in b['plans']) for b in d['buildings'] for n in range(1,b['storeys']+1))


def test_lh_sources_are_referenced_without_approving_policy_or_copying_raw_documents(drawing_result):
    from app.lh_guidance import registry,contract_hash
    ref=registry();assert contract_hash()==canonical_hash(ref)
    assert ref['sources'][0]['effective_date_in_source']=='2024-11-27'
    assert ref['sources'][1]['effective_date_in_source'] is None
    assert ref['sources'][1]['filename_version']=='V2025.01'
    assert all('path' not in s and 'candidate_values_not_applied' not in s for s in ref['sources'])
    known={s['source_id'] for s in ref['sources']}
    assert all(l['source_id'] in known for r in ref['requirements'] for l in r['locators'])
    for candidate in drawing_result['candidates']:
        guide=candidate['plan_view']['guidance']
        assert guide['compliance_status']=='UNKNOWN' and guide['applicability']=='NOT_REVIEWED'
        assert not any(i['status']=='PASS' for i in guide['items'])
        assert candidate['actual_suitability'] is False
