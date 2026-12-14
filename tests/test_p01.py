import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.vworld import VWorld

PNU1, PNU2 = "4145010100100010001", "4145010100100010002"
SECRET = "test-credential-never-in-output"


def client(tmp_path, handler=None, key=SECRET):
    provider = VWorld(key, transport=httpx.MockTransport(handler or (lambda req: httpx.Response(500))))
    return TestClient(create_app(tmp_path / "projects.db", provider))


def response(body):
    return httpx.Response(200, json={"response": body})


def test_persistence_reopen_and_draft_boundary(tmp_path):
    c = client(tmp_path)
    p = c.post("/api/projects", json={"name": "하남", "input_address": "합성도 예제시 가상로 123"}).json()
    r = c.put(f'/api/projects/{p["id"]}', json={"name":p["name"], "input_address":p["input_address"], "expected_revision":1, "selected_parcel_ids":[PNU1,PNU2]})
    assert r.status_code == 200
    reopened = client(tmp_path).get(f'/api/projects/{p["id"]}').json()
    assert reopened["revision"] == 2
    assert reopened["site"]["selected_parcel_ids"] == [PNU1,PNU2]
    assert reopened["site"]["project_boundary"] is None
    assert reopened["site"]["site_area_m2"] is None
    assert reopened["site"]["unknown_reasons"]["project_boundary"]
    assert reopened["site"]["selection_status"] == "DRAFT"
    assert reopened["regulatory_status"] == "UNKNOWN"
    assert len(c.get('/api/projects').json()) == 1


def test_stale_revision_does_not_erase_selection(tmp_path):
    c = client(tmp_path)
    p = c.post('/api/projects', json={"name":"a", "input_address":"가상로 123"}).json()
    body = {"name":"a", "input_address":p["input_address"], "expected_revision":1, "selected_parcel_ids":[PNU1]}
    assert c.put(f'/api/projects/{p["id"]}', json=body).status_code == 200
    body["selected_parcel_ids"] = [PNU2]
    assert c.put(f'/api/projects/{p["id"]}', json=body).status_code == 409
    assert c.get(f'/api/projects/{p["id"]}').json()["site"]["selected_parcel_ids"] == [PNU1]


@pytest.mark.parametrize('ids', [[123], ['000'], [PNU1,PNU1], ['１'*19]])
def test_invalid_pnu_is_rejected(tmp_path, ids):
    c = client(tmp_path)
    p = c.post('/api/projects',json={"name":"a", "input_address":"주소"}).json()
    r=c.put(f'/api/projects/{p["id"]}', json={"name":"a","input_address":"주소","expected_revision":1,"selected_parcel_ids":ids})
    assert r.status_code==422
    assert c.get(f'/api/projects/{p["id"]}').json()["revision"]==1


def test_forbids_provider_geometry_or_secret_persistence(tmp_path):
    c=client(tmp_path)
    assert c.post('/api/projects',json={"name":"a","input_address":"주소","api_key":SECRET}).status_code==422
    p=c.post('/api/projects',json={"name":"a","input_address":"주소"}).json()
    r=c.put(f'/api/projects/{p["id"]}',json={"name":"a","input_address":"주소","expected_revision":1,"geometry":{"secret":SECRET}})
    assert r.status_code==422 and SECRET not in r.text


def test_missing_key_never_calls_provider(tmp_path):
    def fail(req):
        pytest.fail('missing credentials must not call provider')
    c=client(tmp_path,fail,key='')
    assert not c.get('/api/status').json()['provider_configured']
    for path in ['/api/search?q=하남', '/api/parcels?lon=127&lat=37', '/api/map/tiles/10/800/400.png']:
        r=c.get(path)
        assert r.status_code==503 and r.json()['code']=='MISSING_KEY'
        assert r.headers['cache-control']=='no-store'


@pytest.mark.parametrize('code,expected', [('INVALID_KEY','AUTH_ERROR'),('INCORRECT_KEY','AUTH_ERROR'),('OVER_REQUEST_LIMIT','RATE_LIMIT'),('SYSTEM_ERROR','PROVIDER_ERROR')])
def test_provider_errors_are_safe(tmp_path,code,expected):
    c=client(tmp_path,lambda req:response({"status":"ERROR","error":{"code":code,"text":str(req.url)}}))
    r=c.get('/api/search?q=하남')
    assert r.status_code>=500 and r.json()['code']==expected
    assert SECRET not in r.text and 'https://api' not in r.text


@pytest.mark.parametrize('http_status,expected', [(403,'AUTH_ERROR'),(429,'RATE_LIMIT'),(502,'UPSTREAM_ERROR')])
def test_http_failures(tmp_path,http_status,expected):
    r=client(tmp_path,lambda req:httpx.Response(http_status)).get('/api/search?q=하남')
    assert r.json()['code']==expected and r.status_code>=500


def test_multiple_candidates_pagination_and_no_auto_selection(tmp_path):
    def handler(req):
        assert req.url.params['category']=='ROAD' and req.url.params['page']=='2'
        return response({"status":"OK","record":{"total":12},"page":{"total":2},"result":{"items":[
            {"id":"a","address":{"road":"후보 A","parcel":"지번 A"},"point":{"x":"127.2","y":"37.5"}},
            {"id":"b","address":{"road":"후보 B"},"point":{"x":"127.3","y":"37.4"}}]}})
    c=client(tmp_path,handler)
    r=c.get('/api/search?q=하남&page=2')
    assert r.status_code==200
    data=r.json()
    assert data['total']==12 and len(data['candidates'])==2 and data['pages']==2
    assert 'selected' not in data and c.get('/api/projects').json()==[]
    assert data['retention']=='TRANSIENT_ONLY'
    assert SECRET not in r.text


def test_zero_results_is_not_successful_site(tmp_path):
    c=client(tmp_path,lambda req:response({'status':'NOT_FOUND'}))
    r=c.get('/api/search?q=존재하지않는주소')
    assert r.status_code==200 and r.json()['status']=='NOT_FOUND' and r.json()['candidates']==[]
    assert c.get('/api/parcels?lon=127&lat=37').json()['collection']['features']==[]


@pytest.mark.parametrize('body', [{}, {'response':{'status':'NEW'}}, {'response':{'status':'OK','result':{'items':[{'id':'bad','point':{'x':'nan','y':'37'}}]}}}])
def test_malformed_response(tmp_path, body):
    r=client(tmp_path,lambda req:httpx.Response(200,json=body)).get('/api/search?q=하남')
    assert r.status_code==502 and r.json()['code']=='INVALID_RESPONSE'


@pytest.mark.parametrize('kind', ['timeout','connection'])
def test_network_failure(tmp_path,kind):
    def handler(req):
        error=httpx.ReadTimeout if kind=='timeout' else httpx.ConnectError
        raise error(str(req.url),request=req)
    r=client(tmp_path,handler).get('/api/search?q=하남')
    assert r.status_code==502 and SECRET not in r.text


def test_polygons_holes_multipolygon_and_no_geometry_storage(tmp_path):
    outer=[[127,37],[127.1,37],[127.1,37.1],[127,37]]
    hole=[[127.01,37.01],[127.02,37.01],[127.02,37.02],[127.01,37.01]]
    geometry={'type':'MultiPolygon','coordinates':[[outer,hole],[outer]]}
    def handler(req):
        assert req.url.params['geomFilter']=='POINT(127.0 37.0)'
        assert req.url.params['data']=='LP_PA_CBND_BUBUN'
        return response({'status':'OK','record':{'total':1},'page':{'total':1},'result':{'featureCollection':{'type':'FeatureCollection','features':[{'type':'Feature','geometry':geometry,'properties':{'pnu':PNU1,'addr':'시험용 필지'}}]}}})
    c=client(tmp_path,handler)
    r=c.get('/api/parcels?lon=127&lat=37')
    assert r.status_code==200
    assert r.json()['collection']['features'][0]['geometry']==geometry
    assert c.get('/api/projects').json()==[]
    assert b'coordinates' not in (tmp_path/'projects.db').read_bytes()


def test_unknown_provider_geometry_rejected(tmp_path):
    body={'status':'OK','record':{'total':1},'page':{'total':1},'result':{'featureCollection':{'features':[{'geometry':{'type':'Point','coordinates':[127,37]},'properties':{'pnu':PNU1}}]}}}
    r=client(tmp_path,lambda req:response(body)).get('/api/parcels?lon=127&lat=37')
    assert r.status_code==502


def test_local_origin_and_input_limits(tmp_path):
    c=client(tmp_path)
    assert c.post('/api/projects',json={'name':'a','input_address':'주소'},headers={'Origin':'https://another.example'}).status_code==403
    assert c.get('/api/status',headers={'Host':'attacker.example'}).status_code==400
    assert c.get('/api/search?q=x').status_code==422
    assert c.get('/api/parcels?lon=nan&lat=37').status_code==422
    assert c.get('/api/map/tiles/30/1/1.png').status_code==422
    assert c.get('/api/projects/does-not-exist').status_code==404
    assert c.get('/').status_code==200
    assert '사업대지 설정' in c.get('/').text
    assert SECRET not in c.get('/api/status').text


@pytest.mark.parametrize('change', [
    {'response': []}, {'response': 'unexpected'}, {'response': {'status':'ERROR','error':[]}},
    {'response': {'status':'OK','result':[], 'record':{}, 'page':{}}},
    {'response': {'status':'OK','result':{'items':{}}, 'record':{}, 'page':{}}},
    {'response': {'status':'OK','result':{'items':[{}]}, 'record':{}, 'page':{}}},
])
def test_unexpected_container_types_are_safe(tmp_path, change):
    r=client(tmp_path,lambda req:httpx.Response(200,json=change)).get('/api/search?q=하남')
    assert r.status_code==502 and r.json()['code']=='INVALID_RESPONSE'


@pytest.mark.parametrize('collection', [[], 'unexpected', {'features':{}}, {'features':[None]}, {'features':[{'properties':[], 'geometry':{}}]}])
def test_unexpected_parcel_containers_are_safe(tmp_path,collection):
    body={'status':'OK','record':{'total':1},'page':{'total':1},'result':{'featureCollection':collection}}
    r=client(tmp_path,lambda req:response(body)).get('/api/parcels?lon=127&lat=37')
    assert r.status_code==502 and r.json()['code']=='INVALID_RESPONSE'
