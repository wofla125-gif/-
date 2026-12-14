from datetime import datetime, timedelta, timezone
import pytest
from fastapi.testclient import TestClient
from app.main import create_app
from app.store import ProjectStore
from app.models import ProjectCreate, ProjectUpdate
from app.legal_resolution_service import resolve, ResolutionRequest
from app.geometry import GeometryError


def setup(tmp_path):
    store=ProjectStore(tmp_path/'p.db')
    p=store.create(ProjectCreate(name='법규 시험',input_address='이전 검색 주소',planned_use='공동주택'))
    p=store.update(p['id'],ProjectUpdate(name=p['name'],input_address=p['input_address'],expected_revision=1,
        selected_parcel_ids=['1171010100103200000']))
    return store,p


def test_selected_pnu_and_today_default_are_explicit_without_project_write(tmp_path,monkeypatch):
    store,p=setup(tmp_path);calls=[]
    def fake(collector,ids,**kwargs):
        calls.append((ids,kwargs));return {'parcels':[],'fields':{},'reference_date':kwargs['reference_date']}
    monkeypatch.setattr('app.legal_resolution.resolve_site_legal_conditions',fake)
    result=resolve(store,object(),p['id'],ResolutionRequest(expected_revision=2))
    assert calls[0][0]==p['site']['selected_parcel_ids']
    assert calls[0][1]['planned_use']=='공동주택'
    assert result['reference_date']==datetime.now(timezone(timedelta(hours=9))).date().isoformat()
    assert result['reference_date_origin']=='TODAY_DEFAULT'
    assert store.get(p['id'])==p


def test_revision_changed_during_network_request_discards_result(tmp_path,monkeypatch):
    store,p=setup(tmp_path)
    def fake(*args,**kwargs):
        store.update(p['id'],ProjectUpdate(name='변경',input_address=p['input_address'],expected_revision=2,
            selected_parcel_ids=p['site']['selected_parcel_ids']))
        return {}
    monkeypatch.setattr('app.legal_resolution.resolve_site_legal_conditions',fake)
    with pytest.raises(GeometryError) as exc:resolve(store,object(),p['id'],ResolutionRequest(expected_revision=2))
    assert exc.value.code=='REVISION'


def test_endpoint_accepts_date_and_exposes_no_key(tmp_path,monkeypatch):
    store,p=setup(tmp_path)
    def fake(collector,ids,**kwargs):return {'parcels':[],'fields':{},'reference_date':kwargs['reference_date'],'planned_use':kwargs['planned_use']}
    monkeypatch.setattr('app.legal_resolution.resolve_site_legal_conditions',fake)
    client=TestClient(create_app(tmp_path/'p.db'))
    url=f'/api/projects/{p["id"]}/legal-resolution'
    result=client.post(url,json={'expected_revision':2,'reference_date':'2025-01-01'})
    assert result.status_code==200
    assert result.json()['reference_date_origin']=='REQUESTED'
    assert result.json()['reference_date']=='2025-01-01'
    assert client.post(url,json={'expected_revision':1}).status_code==409
    assert client.post(url,json={'expected_revision':2,'reference_date':'not-date'}).status_code==422
    assert store.get(p['id'])['revision']==2
