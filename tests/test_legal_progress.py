"""Owned synthetic DB/source tests; no live user server, keys or providers."""
import asyncio
import copy
from datetime import date
import json
from threading import Event, BoundedSemaphore
import pytest
from fastapi.testclient import TestClient
from app.main import create_app
from app.models import ProjectCreate, ProjectUpdate
from app.store import ProjectStore
from app.legal_resolution_service import resolve, ResolutionRequest, ResolutionCancelled
from app.legal_resolution import resolve_site_legal_conditions
from app.geometry import GeometryError
from app.vworld import ProviderError

PNU='1171010100103200000'


def project(tmp_path):
    store=ProjectStore(tmp_path/'p.db')
    p=store.create(ProjectCreate(name='진행률 합성 시험',input_address='합성 주소',planned_use='공동주택'))
    p=store.update(p['id'],ProjectUpdate(name=p['name'],input_address=p['input_address'],expected_revision=1,selected_parcel_ids=[PNU]))
    return store,p


def dossier(when):
    return {'parcels':[], 'fields':{}, 'failures':[], 'reference_date':when, 'status':'COLLECTED'}


def test_today_overrides_saved_date_but_request_date_wins_and_rolls_over(monkeypatch):
    p={'id':'p','revision':2, 'input_address':'주소', 'site':{'selected_parcel_ids':[PNU]},
       'regulations':{'context':{'reference_date':'2020-01-01','planned_use':'공동주택'}}}
    class Store:
        def get(self,_):return copy.deepcopy(p)
    monkeypatch.setattr('app.legal_resolution.resolve_site_legal_conditions',lambda *a,**k:dossier(k['reference_date']))
    monkeypatch.setattr('app.legal_resolution_service.today_kst',lambda:date(2026,11,3))
    result=resolve(Store(),object(),'p',ResolutionRequest(expected_revision=2))
    assert (result['reference_date'],result['reference_date_origin'])==('2026-11-03','TODAY_DEFAULT')
    monkeypatch.setattr('app.legal_resolution_service.today_kst',lambda:date(2026,11,4))
    assert resolve(Store(),object(),'p',ResolutionRequest(expected_revision=2))['reference_date']=='2026-11-04'
    explicit=resolve(Store(),object(),'p',ResolutionRequest(expected_revision=2,reference_date=date(2025,1,1)))
    assert (explicit['reference_date'],explicit['reference_date_origin'])==('2025-01-01','REQUESTED')
    assert p['regulations']['context']['reference_date']=='2020-01-01'


def test_actual_stages_surround_source_calls_and_never_send_100(monkeypatch):
    events=[];work=[]
    class Collector:
        def parcel_sheet(self,pnu):
            assert events[-1]['stage']=='SHEET';work.append('sheet')
            return {'pnu':pnu,'returned_pnu':pnu,'identity_status':'PNU_AND_VISIBLE_LOT_MATCHED','designations':[]}
    def materials(*a,**k):
        assert events[-1]['stage']=='MATERIALS';work.append('materials');return {'groups':[]}
    def originals(*a,**k):
        assert events[-1]['stage']=='ORIGINALS';work.append('originals');k['checkpoint']('조례 제1조 원문 조회');return [],[]
    def plan(*a,**k):
        assert events[-1]['stage']=='PLAN';work.append('plan');return {}
    monkeypatch.setattr('app.legal_resolution.collect_materials',materials)
    monkeypatch.setattr('app.legal_resolution._fetch_originals',originals)
    monkeypatch.setattr('app.plan_tracking.collect_plan_trace',plan)
    result=resolve_site_legal_conditions(Collector(),[PNU],reference_date='2026-11-03',planned_use='공동주택',progress=events.append)
    assert work==['sheet','materials','originals','plan']
    assert [e['stage'] for e in events]==['SHEET','MATERIALS','ORIGINALS','ORIGINALS','PLAN','CONDITIONS','PARCEL_DONE']
    assert [e['percent'] for e in events]==[0,19,38,38,57,76,95]
    assert result['legal_status']=='UNKNOWN' and result['calculation_enabled'] is False


def test_stream_order_result_and_sync_compatibility(tmp_path,monkeypatch):
    store,p=project(tmp_path)
    def fake(*a,**k):
        if k.get('progress'):
            k['progress']({'percent':19,'stage':'MATERIALS','label':'규제법령집 조회'})
        return dossier(k['reference_date'])
    monkeypatch.setattr('app.legal_resolution.resolve_site_legal_conditions',fake)
    client=TestClient(create_app(tmp_path/'p.db'));url=f'/api/projects/{p["id"]}/legal-resolution'
    response=client.post(url+'/stream',json={'expected_revision':2})
    assert response.status_code==200 and response.headers['content-type'].startswith('application/x-ndjson')
    events=[json.loads(line) for line in response.text.splitlines()]
    assert [e.get('percent') for e in events[:-1]]==[0,19,98]
    assert events[-1]['type']=='result' and events[-1]['data']['input_revision']==2
    assert client.post(url,json={'expected_revision':2}).status_code==200
    assert client.get('/api/status').json()['legal_progress_version']=='site-legal-progress-1'
    assert store.get(p['id'])==p


@pytest.mark.parametrize('failure',['revision','provider','unexpected'])
def test_stream_failure_has_no_result_or_completion(tmp_path,monkeypatch,failure):
    store,p=project(tmp_path)
    def fake(*a,**k):
        if failure=='revision':
            store.update(p['id'],ProjectUpdate(name='새 입력',input_address=p['input_address'],expected_revision=2,selected_parcel_ids=[PNU]))
            k['progress']({'percent':19,'stage':'MATERIALS','label':'규제법령집 조회'})
        if failure=='provider':raise ProviderError('SOURCE_FAILED','공식자료 조회 실패',502)
        raise RuntimeError('secret-bearing upstream diagnostic')
    monkeypatch.setattr('app.legal_resolution.resolve_site_legal_conditions',fake)
    client=TestClient(create_app(tmp_path/'p.db'))
    response=client.post(f'/api/projects/{p["id"]}/legal-resolution/stream',json={'expected_revision':2})
    events=[json.loads(line) for line in response.text.splitlines()]
    assert events[-1]['type']=='error'
    assert events[-1]['code']=={'revision':'REVISION','provider':'SOURCE_FAILED','unexpected':'LEGAL_QUERY_FAILED'}[failure]
    assert all(e['type']!='result' and e.get('percent',0)<100 for e in events)
    assert 'secret-bearing' not in response.text


def test_stream_prevalidation_and_capacity(tmp_path,monkeypatch):
    _,p=project(tmp_path);client=TestClient(create_app(tmp_path/'p.db'))
    url=f'/api/projects/{p["id"]}/legal-resolution/stream'
    assert client.post(url,json={'expected_revision':1}).status_code==409
    assert client.post(url,json={'expected_revision':2,'reference_date':'invalid'}).status_code==422
    monkeypatch.setattr('app.legal_resolution_stream._SLOTS',BoundedSemaphore(0))
    response=client.post(url,json={'expected_revision':2})
    assert response.status_code==503 and response.json()['code']=='LEGAL_QUERY_BUSY'


def test_disconnect_stops_followup_stage_and_returns_worker_slot(tmp_path,monkeypatch):
    from app.legal_resolution_stream import stream_response
    store,p=project(tmp_path);blocked=Event();release=Event();stopped=Event();advanced=[]
    def fake(*a,**k):
        blocked.set()
        assert release.wait(5)
        try:k['progress']({'percent':19,'stage':'MATERIALS','label':'규제법령집 조회'})
        except ResolutionCancelled:stopped.set();raise
        advanced.append(True)
        return dossier(k['reference_date'])
    monkeypatch.setattr('app.legal_resolution.resolve_site_legal_conditions',fake)
    slots=BoundedSemaphore(1);monkeypatch.setattr('app.legal_resolution_stream._SLOTS',slots)
    async def consume():
        response=stream_response(store,object(),p['id'],ResolutionRequest(expected_revision=2))
        first=await anext(response.body_iterator)
        assert json.loads(first)['percent']==0
        assert blocked.wait(5)
        await response.body_iterator.aclose()
    try:asyncio.run(consume())
    finally:release.set()
    assert stopped.wait(5) and not advanced
    # The worker releases in its finally block immediately after cancellation.
    import time
    deadline=time.monotonic()+5
    while time.monotonic()<deadline:
        if slots.acquire(blocking=False):slots.release();break
        time.sleep(.01)
    else:pytest.fail('cancelled worker kept its slot')


def test_header_send_failure_cancels_unstarted_stream(tmp_path, monkeypatch):
    from app.legal_resolution_stream import stream_response
    store,p=project(tmp_path)
    blocked,release,stopped=Event(),Event(),Event()
    advanced=[]
    def fake(*a,**k):
        blocked.set()
        assert release.wait(5)
        try:k['progress']({'percent':19,'stage':'MATERIALS','label':'규제법령집 조회'})
        except ResolutionCancelled:stopped.set();raise
        advanced.append(True)
        return dossier(k['reference_date'])
    monkeypatch.setattr('app.legal_resolution.resolve_site_legal_conditions',fake)
    slots=BoundedSemaphore(1)
    monkeypatch.setattr('app.legal_resolution_stream._SLOTS',slots)
    async def consume():
        response=stream_response(store,object(),p['id'],ResolutionRequest(expected_revision=2))
        assert blocked.wait(5)
        async def send(event):
            assert event['type']=='http.response.start'
            raise RuntimeError('connection closed before headers')
        async def receive():return {'type':'http.disconnect'}
        with pytest.raises(RuntimeError,match='before headers'):
            await response({'type':'http','asgi':{'spec_version':'2.4'}},receive,send)
    try:asyncio.run(consume())
    finally:release.set()
    assert stopped.wait(5) and not advanced
    assert slots.acquire(timeout=5)
    slots.release()
