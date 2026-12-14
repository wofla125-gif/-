"""Finite small-model oracle and owned P06 example; no real site assumptions."""
import copy
import json
from pathlib import Path

from app.search_store import SearchStore
from app.models import ProjectCreate
from app.building_library import TemplateInput, LibrarySelection, evaluate_template
from research.implementation.p04_fixture import packet as toy_template
from research.implementation.p05_fixture import context

ROOT=Path(__file__).resolve().parents[2]


def small_store(path,known=True):
    s=SearchStore(path);p=s.create(ProjectCreate(name='SYNTHETIC_TEST P06 small',input_address='실대지 없음',data_class='SYNTHETIC_TEST'))
    raw=toy_template();r=s.save_template(p['id'],p['revision'],evaluate_template(TemplateInput(expected_revision=p['revision'],**raw),p));p=r['project'];v=r['template']
    p=s.select_templates(p['id'],LibrarySelection(expected_revision=p['revision'],version_ids=[v['id']]))
    ctx=context()
    if known:
        for rule in ctx['rules']:
            if rule['kind'] in ['SUNLIGHT','FIRE_EGRESS_ACCESS']:
                rule.update(applicability='NOT_APPLICABLE',reason='SYNTHETIC_TEST 유한 조합 산술 시험에 한정한 명시 제외. 실제 적용 제외 아님')
    data={'name':'SYNTHETIC_TEST P06 finite oracle','data_class':'SYNTHETIC_TEST','unit':'m','axis_order':'xy',
          'template_version_ids':[v['id']],'anchors':[[10.,20.],[80.,20.]],'rotations_deg':[0.],
          'max_buildings':2,'strategy':'EXHAUSTIVE','seed':42,'diversity_distance_m':5.,'test_context':ctx,'change_reason':'T-17 finite oracle'}
    return s,p,v,data


def demo(versions):
    return {'name':'SYNTHETIC_TEST P06 반복 배치 탐색','data_class':'SYNTHETIC_TEST','unit':'m','axis_order':'xy',
            'template_version_ids':[v['id'] for v in versions if v['template_key'] in ['test59_pair','test84_pair','test_mix_top','test59_pair_low','test84_pair_low']],
            'grid':{'x_min_m':10.,'x_max_m':290.,'y_min_m':20.,'y_max_m':100.,'step_m':'40'},
            'rotations_deg':[0.,90.],'max_buildings':20,'strategy':'HEURISTIC','seed':42,'diversity_distance_m':5.,
            'test_context':context(),'change_reason':'독자 작성 대지·시험 규칙·등록 층 구성으로 생성/P05 재검사. 실제 최대 세대수 산출 아님'}


if __name__=='__main__':
    d=demo([]);d.pop('template_version_ids');d['template_keys']=['test59_pair','test84_pair','test_mix_top','test59_pair_low','test84_pair_low']
    (ROOT/'app/static/search-test-domain.json').write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print('Wrote owned finite search example')
