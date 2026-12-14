"""Owned synthetic P05 conditions and placements. All numbers are test assumptions."""
import json
from pathlib import Path
from shapely.geometry import box, mapping
from app.building_library import TemplateInput, LibrarySelection, evaluate_template
from app.models import ProjectCreate
from app.store import ProjectStore

ROOT=Path(__file__).resolve().parents[2]


def geo(g): return json.loads(json.dumps(mapping(g)))


def context():
    ev={'reference':'local-synthetic-p05','reference_date':'2026-10-21','scope':'SYNTHETIC_TEST 모델 내부에만 적용',
        'procedure':'테스트 조건을 명시한 좌표·층별 원장·면적·산식에 적용. 법정 기준 아님'}
    values={'BOUNDARY_SETBACK':5,'ROAD_SETBACK':5,'BUILDING_SEPARATION':12,'HEIGHT':20,'STOREYS':6,'COVERAGE':25,'FAR':120}
    rules=[{'kind':k,'applicability':'APPLIES','evidence':ev,'reason':'독자 합성 시험 조건 · 실제 대지 법규 아님',
            **({'value':v} if v is not None else {})} for k,v in values.items()]
    rules.extend([{'kind':k,'applicability':'APPLIES','evidence':ev,'reason':'독자 합성 시험 조건 · 법규 인증 아님',
                   **({'allowed':True} if k=='USE_ELIGIBILITY' else {})}
                  for k in ['USE_ELIGIBILITY','BUILDING_LINE','FACILITIES','PARKING_DEMAND','SUNLIGHT','FIRE_EGRESS_ACCESS']])
    return {'data_class':'SYNTHETIC_TEST','coordinate_system':'LOCAL_METRE',
            'source':{'id':'p05_owned','title':'SYNTHETIC_TEST 평가기 회귀 대지·규칙','provider':'프로젝트 자체 작성',
                      'reference':'local-synthetic-p05','as_of':'2026-10-21','acquired_on':'2026-10-21','retention':'USER_OWNED',
                      'rights_basis':'개발 시험을 위해 독자 작성한 좌표·가정. 실제 필지 또는 법정 수치가 아님',
                      'data_class':'SYNTHETIC_TEST','source_accuracy_m':0},
            'site_geometry':geo(box(0,0,360,160)),'regulatory_site_area_m2':57600,
            'roads':[geo(box(-20,-10,380,0))],'buildable_geometry':geo(box(5,5,355,155)),
            'rules':rules,'area_policy':{'coverage_components':['UNIT','CORE','COMMON','SERVICE','WALL'],
                'far_components_by_floor_kind':{'RESIDENTIAL':['UNIT','CORE','COMMON','WALL'],'PILOTIS':[],'ROOF':[],'OTHER':[]}},
            'parking_policy':{'residential_bands':[{'min_exclusive_m2':'0','max_exclusive_m2':'60','per_dwelling_minimum':'1.0'},
                {'min_exclusive_m2':'60','max_exclusive_m2':None,'per_dwelling_minimum':'1.2'}],
                'non_residential_rates':[{'use_code':'SHOP','area_divisor_m2':'150'}],'rounding_scope':'PROJECT',
                'quotas':[{'kind':'EV','fraction':'0.1','included_in_total':True},{'kind':'ACCESSIBLE','fraction':'0.04','included_in_total':True}]},
            'mix_policy':'EXACT_3_7','facilities':[{'id':'landscape','kind':'LANDSCAPE','geometry':geo(box(20,120,80,145))}],
            'facility_needs':[{'kind':'LANDSCAPE','min_dwelling_trigger':0,'base_area_m2':0,'per_dwelling_area_m2':5}],
            'sun_samples':[{'direction_to_sun':[0,2**-.5,2**-.5],'represented_minutes':30},
                           {'direction_to_sun':[0,-2**-.5,2**-.5],'represented_minutes':30}],
            'sun_probes':[{'id':'probe_front','point':[12,18,1.5]}]}


def packet(project,versions):
    bykey={v['template_key']:v['id'] for v in versions}
    return {'candidate_key':'p05_test_candidate','name':'SYNTHETIC_TEST 3:7 배치 독립 평가','data_class':'SYNTHETIC_TEST','unit':'m','axis_order':'xy',
            'placements':[{'id':f'b{i+1}','template_version_id':bykey['test59_pair' if i<3 else 'test84_pair'],
                           'x_m':float(10+(i%5)*65),'y_m':float(20+(i//5)*50),'rotation_deg':0,'base_elevation_m':0}
                          for i in range(10)],'test_context':context(),'change_reason':'P05 독립 검사·경계값·UNKNOWN 회귀'}


def setup_store(path):
    store=ProjectStore(path)
    p=store.create(ProjectCreate(name='SYNTHETIC_TEST P05',input_address='실대지 없음',data_class='SYNTHETIC_TEST'))
    versions=[]
    for key in ['test59_pair','test84_pair','test_mix_top']:
        raw=json.loads((ROOT/f'app/static/test-library/{key}.json').read_text(encoding='utf-8'))
        r=store.save_template(p['id'],p['revision'],evaluate_template(TemplateInput(expected_revision=p['revision'],**raw),p))
        p=r['project'];versions.append(r['template'])
    p=store.select_templates(p['id'],LibrarySelection(expected_revision=p['revision'],version_ids=[v['id'] for v in versions]))
    return store,p,versions


if __name__=='__main__':
    (ROOT/'app/static/evaluation-test-context.json').write_text(json.dumps(context(),ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print('Wrote owned SYNTHETIC_TEST context')
