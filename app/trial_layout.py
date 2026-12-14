"""Request-local trial layouts: real transient parcel + bundled synthetic buildings.

No store, worker, cache, external AI or persistent selection is used here.
The narrow engine flag cannot be supplied to the ordinary persisted APIs.
"""
import copy
import json
from pathlib import Path

from pydantic import Field

from .building_library import TemplateInput, evaluate_template
from .geometry import GeometryError, canonical_hash, evaluate_boundary
from .layout_search import advance, initial_state, prepare, rank
from .models import BoundaryInput
from .search_domain import build_search_domain
from .separation_policy import resolve as separation_profile
from .building_separation import VERSION as SEPARATION_VERSION
from .plan_drawing import VERSION as DRAWING_VERSION
from .lh_guidance import contract_hash as guidance_hash
from .design_orientation import POLICY as ORIENTATION_POLICY

VERSION = 'transient-trial-3'
BUILTINS = ('test59_pair', 'test84_pair', 'test_mix_top')


class TrialLayoutInput(BoundaryInput):
    trial_seed: int = Field(default=42, ge=0, le=2147483647, strict=True)


def builtin_trial_versions(project):
    versions=[]
    for key in BUILTINS:
        packet=json.loads((Path(__file__).parent/'static/test-library'/f'{key}.json').read_text(encoding='utf-8'))
        row=evaluate_template(TemplateInput(expected_revision=project['revision'],**packet),
                              {**project,'data_class':'SYNTHETIC_TEST'})
        row.update(id='trial_'+key,project_id=project['id'],version=1)
        row['sha256']=canonical_hash(row)
        versions.append(row)
    return versions


def preview(data: TrialLayoutInput, project):
    if project['data_class'] != 'REAL':
        raise GeometryError('TRIAL_REAL_SITE', '현재 실제 대지의 시험 배치 전용 기능입니다.', 409)
    if not data.project_scope_confirmed or project['site']['selection_status'] != 'SCOPE_CONFIRMED':
        raise GeometryError('TRIAL_SCOPE', '선택한 전체 필지를 사업범위로 저장한 뒤 다시 실행하세요.', 409)
    if any(s.retention != 'TRANSIENT_ONLY' or s.data_class != 'REAL' for s in data.sources):
        raise GeometryError('TRIAL_TRANSIENT_SOURCE', '이 경로는 선택 필지의 일시 열람 도형만 사용합니다.', 422)
    # Do not quietly ignore reviewed exclusions/roads in this narrow preview route.
    if (data.exclusions or data.roads or data.surrounding or
            any(getattr(data, k) != 'UNKNOWN' for k in
                ('exclusions_status', 'roads_status', 'surrounding_status'))):
        raise GeometryError('TRIAL_SCOPE_UNSUPPORTED', '시험 배치는 지도 필지 외곽만 검토합니다. 도로·제외구역·주변 조건은 별도 상세 검토가 필요합니다.', 422)
    boundary_data = BoundaryInput.model_validate(data.model_dump(exclude={'trial_seed'}))
    boundary = json.loads(json.dumps(evaluate_boundary(boundary_data, project), allow_nan=False))
    boundary.update(id='trial_boundary', project_id=project['id'], data_class='REAL',
                    object_type='TransientTrialBoundary')
    boundary['sha256'] = canonical_hash(boundary)
    trial = copy.deepcopy(project)
    trial['trial_separation_policy']=separation_profile(project)
    trial['site'].update(boundary_version_id=boundary['id'], boundary_is_current=True)
    versions = builtin_trial_versions(trial)
    trial['library']['selected_version_ids'] = [v['id'] for v in versions]
    trial['library']['selection_sha256'] = canonical_hash([(v['id'], v['sha256']) for v in versions])
    domain = build_search_domain(trial, versions, boundary, seed=data.trial_seed, transient_trial=True)
    result = {
        'version': VERSION, 'project_id': project['id'], 'project_revision': project['revision'],
        'status': 'TRIAL_PREVIEW', 'can_persist': False, 'mode': 'TRANSIENT_ONLY',
        'site_data_class': 'REAL', 'building_data_class': 'SYNTHETIC_TEST',
        'actual_site_verified': False, 'legal_status': 'UNKNOWN',
        'actual_valid_parking_capacity': None, 'optimality_claim': None,
        'templates': [{'id': v['id'], 'name': v['name'], 'sha256': v['sha256']} for v in versions],
        'domain': domain['receipt'], 'candidates': [], 'attempts': 0, 'evaluations': 0,
        'trial_seed': data.trial_seed,
        'separation_engine_version':SEPARATION_VERSION,
        'trial_contract_sha256':canonical_hash({'version':VERSION,'orientation':ORIENTATION_POLICY['version'],'profile':trial['trial_separation_policy']['sha256'],
            'drawing':DRAWING_VERSION,
            'guidance':guidance_hash(),
            'engine':SEPARATION_VERSION,'templates':[v['sha256'] for v in versions],
            'wall_metadata':json.loads((Path(__file__).parent/'static/test-library/separation-metadata.json').read_text(encoding='utf-8'))}),
        'separation_policy':trial['trial_separation_policy'],
        'notice': '현재 필지 외곽에 시험 주동을 놓고 벽면별 인동거리 일반기준을 조건부 검사한 임시 배치입니다. 지구계획·예외·법정 높이·일조·진입도로·주차 적합성은 미검증이며 저장·최종 선택되지 않습니다.',
    }
    if trial['trial_separation_policy']['daylight_height_ratio'] is None:
        result['notice']='현재 관할·기준일의 인동거리 검토본이 없어 거리 기준을 적용하지 못했습니다. 외곽·겹침 중심의 임시 시험 배치이며 법규·인동거리·일조·주차 적합성 미검증, 저장·최종 선택되지 않습니다.'
    if domain['search_input'] is None:
        result.update(status='NO_TRIAL_FOUND', reason='이번 유한 위치 표본에서는 시험 주동이 들어가는 위치를 찾지 못했습니다. 실제 대지의 건축 불가 판정은 아닙니다.')
        return result
    search = domain['search_input']
    prepared = prepare(search, trial, versions, boundary, transient_trial=True)
    state = advance(search, initial_state(search, prepared), prepared, trial, versions, boundary, 4, transient_trial=True)
    rows = sorted(state['archives']['verified']+state['archives']['conditional'], key=rank)
    # This is a bounded interactive batch, never an optimality/completion claim.
    result.update(candidates=[{**r, 'trial_only': True, 'can_persist': False,
                              'actual_suitability': False} for r in rows],
                  attempts=state['attempts'], evaluations=state['evaluations'],
                  spacing_repairs_proposed=state.get('spacing_repairs_proposed',0),
                  spacing_generation_work=prepared.get('_separation_generation_stats',{}),
                  spacing_last_row=prepared.get('_separation_row_diagnostics'),
                  failed_by_rule=state['failed_by_rule'], unknown_by_rule=state['unknown_by_rule'])
    if not rows:
        result.update(status='NO_TRIAL_FOUND', reason='이번 묶음에서는 검사 범위를 만족하는 시험 배치를 찾지 못했습니다. 다른 배치를 더 탐색할 수 있습니다.')
    return result
