import pytest
from app.vworld import parcel_map_label
from test_p01 import client,response,PNU1


def test_viewport_is_bounded_box_and_returns_transient_provider_label(tmp_path):
    seen=[]
    def handler(req):
        seen.append(req.url.params)
        return response({'status':'OK','record':{'total':1},'page':{'total':1},'result':{'featureCollection':{
            'type':'FeatureCollection','features':[{'type':'Feature','properties':{'pnu':'4145010100102890014','jibun':'289-14 대','addr':'시험동 289-14'},
            'geometry':{'type':'Polygon','coordinates':[[[127,37],[127.001,37],[127.001,37.001],[127,37]]]}}]}}})
    c=client(tmp_path,handler)
    r=c.get('/api/parcels/viewport?west=127&south=37&east=127.001&north=37.001')
    assert r.status_code==200 and r.headers['cache-control']=='no-store'
    assert seen[0]['geomFilter']=='BOX(127.0,37.0,127.001,37.001)' and 'buffer' not in seen[0]
    assert seen[0]['size']=='100'
    assert r.json()['collection']['features'][0]['properties']['map_label']=='289-14 대'
    assert r.json()['retention']=='TRANSIENT_ONLY'
    assert c.get('/api/projects').json()==[]


@pytest.mark.parametrize('query',[
    'west=127&south=37&east=128&north=38',
    'west=127&south=37&east=127.018&north=37.012',
    'west=127&south=37&east=128&north=37.00001',
    'west=128&south=37&east=127&north=37.001',
    'west=127&south=38&east=127.001&north=37',
    'west=nan&south=37&east=127.001&north=37.001',
    'west=127&south=37&east=127.001&north=37.001&page=7',
])
def test_invalid_or_oversize_view_never_calls_provider(tmp_path,query):
    def handler(req):pytest.fail('invalid viewport must not call provider')
    assert client(tmp_path,handler).get('/api/parcels/viewport?'+query).status_code==422


@pytest.mark.parametrize('props,pnu,expected',[
    ({'jibun':'289-14 대'},'4145010100102890014','289-14 대'),
    ({},'4145010100102890014','289-14'),
    ({'jibun':'다른 필지 13 대'},'4145010100102890014','289-14'),
    ({'jibun':'산 12 임'},'4145010100200120000','산 12 임'),
    ({'jibun':'산 12 임'},'4145010100100120000','12'),
    ({'jibun':'12 대'},'4145010100200120000','산 12'),
    ({'jimok':'대지'},PNU1,'1-1 대지'),
    ({'jimok':'08'},PNU1,'1-1'),
])
def test_labels_do_not_invent_category(props,pnu,expected):
    assert parcel_map_label(props,pnu)==expected
