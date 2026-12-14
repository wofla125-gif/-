from fastapi.testclient import TestClient
from app.main import create_app
from app.layout_handoff import prepare
from app.real_rules import save
from test_real_connections import real_fixture, rules_input


def test_reviewed_site_rules_export_and_date_binding(tmp_path, monkeypatch):
    import json
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    store, project, _, boundary = real_fixture(tmp_path)
    data = rules_input(project)
    height = data.decisions[0]
    height.policy.update(proposed_base_elevation_m=3)
    for kind, unit, value in [('STOREYS', 'storeys', 12), ('BOUNDARY_SETBACK', 'm', 2), ('FAR', 'percent', 220)]:
        data.decisions.append(height.model_copy(update={'kind': kind, 'unit': unit, 'value': value, 'policy': None}))
    p = save(store, project['id'], data)['project']
    client = TestClient(create_app(store.path))
    url = f"/api/projects/{p['id']}/layout-handoff"
    args = {'reference_date': str(data.reference_date), 'expected_revision': p['revision']}
    response = client.get(url, params=args)
    assert response.status_code == 200, response.text
    packet = response.json()
    inp = packet['layout_input']
    assert inp['site'] == boundary['local']['geometry']
    assert inp['origin_reference']['origin'] == boundary['local']['origin']
    bundle = inp['rule_bundle']
    assert bundle['site_area_m2'] == 40000
    assert [(r['measurement'], r['value']) for r in bundle['rules']] == [
        ('LOCAL_DATUM_TO_TOP', 5), ('ALL_LEDGER_STOREY_COUNT', 12), ('OUTLINE_TO_SITE_BOUNDARY', 2)]
    assert packet['reviewed_limits'][-1]['applied'] is False
    assert 'original_input' not in response.text
    assert client.get(url, params={**args,'expected_revision': 1}).status_code == 409
    other = client.get(url, params={**args,'reference_date':'2026-11-01'}).json()
    assert other['layout_input']['rule_bundle'] is None and other['issues']
    lookup = [{'pnu': p['site']['selected_parcel_ids'][0], 'found': ['FAR']}]
    assert client.post(url, json={**args, 'lookup_parcels': lookup}).status_code == 200
    saved = tmp_path/'SitePlanningWorkspace/layout-handoff/selected-site.json'
    assert json.loads(saved.read_text('utf-8')) == {**packet, 'lookup': {'parcels': lookup, 'failed_parcels': 0}}
    lookup[0]['pnu'] = '4145010100100010002'
    previous = saved.read_bytes()
    assert client.post(url, json={**args, 'lookup_parcels': lookup}).status_code == 409
    assert saved.read_bytes() == previous


def test_saved_parcels_without_reviewed_geometry_have_actionable_status(tmp_path):
    from app.models import ProjectCreate
    from app.store import ProjectStore
    store = ProjectStore(tmp_path/'missing.db')
    p = store.create(ProjectCreate(name='Saved site',input_address='QA address', selected_parcel_ids=['4145010100100010001']))
    result = prepare(store, p['id'], p['revision'], '2026-11-15')
    assert result['layout_input'] is None
    assert any('사업경계' in s for s in result['issues'])
    assert any('적용 규칙' in s for s in result['issues'])
