import json
import re
from pathlib import Path

import pytest
from app.building_uses import CATALOG, NAMES
from app.models import ProjectCreate, ProjectUpdate
from app.store import ProjectStore, ConflictError
from app.real_rules import binding
from app.design_readiness import inspect
from test_p01 import client


def test_catalog_and_sidebar_agree():
    assert len(NAMES) == 30
    assert {'교정시설', '국방ㆍ군사시설', '야영장 시설'} <= NAMES
    html = Path('app/static/index.html').read_text(encoding='utf-8')
    sidebar = html.split('<aside')[1].split('</aside>')[0]
    options = re.search(r'<select id="legal-use"[^>]*>(.*?)</select>', sidebar).group(1)
    assert set(re.findall(r'<option value="([^"]+)"', options)) == NAMES
    assert html.count('id="legal-use"') == 1
    assert CATALOG['annex_amended_on'] == '2025-10-01'


def test_api_roundtrip_and_omitted_field_preserves_use(tmp_path):
    c = client(tmp_path)
    p = c.post('/api/projects', json={'name':'용도 시험', 'input_address':'시험 주소', 'planned_use':'공동주택'}).json()
    url = '/api/projects/' + p['id']
    assert p['regulations']['context']['planned_use'] == '공동주택'
    fields = {'name':p['name'], 'input_address':p['input_address'], 'expected_revision':1}
    assert c.put(url, json=fields).status_code == 200
    assert client(tmp_path).get(url).json()['regulations']['context']['planned_use'] == '공동주택'
    fields.update(expected_revision=2, planned_use='업무시설')
    assert c.put(url, json=fields).json()['regulations']['context']['planned_use'] == '업무시설'
    fields.update(expected_revision=3, planned_use=None)
    assert c.put(url, json=fields).json()['regulations']['context']['planned_use'] == '공동주택'


@pytest.mark.parametrize('value', ['아무 시설', '<script>alert(1)</script>', '교정 및 군사시설'])
def test_non_catalog_new_values_are_rejected(tmp_path, value):
    c=client(tmp_path)
    assert c.post('/api/projects',json={'name':'시험','input_address':'시험','planned_use':value}).status_code == 422
    assert c.get('/api/projects').json() == []


def test_changed_use_invalidates_rules_not_geometry_and_conflicts_are_atomic(tmp_path):
    store=ProjectStore(tmp_path/'p.db')
    p=store.create(ProjectCreate(name='시험',input_address='시험',planned_use='공동주택'))
    p['regulations'].update(draft_id='old-draft',is_current=True,status='REVIEWED',scope_policy_version=p['business_scope']['policy_version'])
    p['site'].update(boundary_version_id='owned-boundary',boundary_is_current=True,boundary_status='GEOMETRY_REVIEWED')
    with store.connect() as db:
        db.execute('UPDATE projects SET body=? WHERE id=?',(json.dumps(p),p['id']))
    old_binding=binding(p)
    fields=dict(name='시험',input_address='시험',expected_revision=1,planned_use='업무시설')
    updated=store.update(p['id'],ProjectUpdate(**fields))
    assert updated['regulations']['context']['planned_use']=='업무시설'
    assert updated['regulations']['status']=='STALE'
    assert not updated['regulations']['is_current']
    assert binding(updated)!=old_binding
    assert updated['site']==p['site']
    with pytest.raises(ConflictError):
        store.update(p['id'],ProjectUpdate(**{**fields,'planned_use':'단독주택'}))
    assert store.get(p['id'])['regulations']['context']['planned_use']=='업무시설'


def test_legacy_specific_use_is_not_silently_reclassified(tmp_path):
    store=ProjectStore(tmp_path/'p.db')
    p=store.create(ProjectCreate(name='시험',input_address='시험'))
    p['regulations']['context']['planned_use']='공동주택(아파트)'
    with store.connect() as db:
        db.execute('UPDATE projects SET body=? WHERE id=?',(json.dumps(p),p['id']))
    updated=store.update(p['id'],ProjectUpdate(name='시험',input_address='시험',expected_revision=1,planned_use='공동주택(아파트)'))
    assert updated['regulations']['context']['planned_use']=='공동주택(아파트)'


def test_other_uses_do_not_trigger_apartment_generator(tmp_path):
    p=ProjectStore(tmp_path/'p.db').create(ProjectCreate(name='시험',input_address='시험',planned_use='업무시설'))
    ready=inspect(p)
    assert not ready['can_search_conditionally']
    assert 'BUILDING_USE_GENERATOR' in ready['conditional_missing']
    assert '공동주택용' in ready['reason']


def test_blank_legacy_use_defaults_without_rewriting_saved_record(tmp_path):
    store = ProjectStore(tmp_path/'p.db')
    p = store.create(ProjectCreate(name='시험', input_address='시험'))
    assert p['regulations']['context']['planned_use'] == '공동주택'
    p['regulations']['context']['planned_use'] = None
    p['regulations'].update(draft_id='old', is_current=True, status='REVIEWED',
                            scope_policy_version=p['business_scope']['policy_version'])
    original = json.dumps(p)
    with store.connect() as db:
        db.execute('UPDATE projects SET body=? WHERE id=?', (original, p['id']))
    projected = store.get(p['id'])
    assert projected['regulations']['context']['planned_use'] == '공동주택'
    assert projected['regulations']['status'] == 'STALE'
    assert projected['revision'] == p['revision']
    with store.connect() as db:
        assert db.execute('SELECT body FROM projects WHERE id=?', (p['id'],)).fetchone()[0] == original


def test_omitted_update_preserves_explicit_nonresidential_use(tmp_path):
    store = ProjectStore(tmp_path/'p.db')
    p = store.create(ProjectCreate(name='시험', input_address='시험', planned_use='업무시설'))
    updated = store.update(p['id'], ProjectUpdate(name='새 이름', input_address='시험', expected_revision=1))
    assert updated['regulations']['context']['planned_use'] == '업무시설'
