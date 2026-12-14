"""T-05, T-06, T-37: known plane areas, malformed contracts, retention and versions."""
import copy
import json
import sqlite3

import pytest
from fastapi.testclient import TestClient
from pyproj import Transformer

from app.main import create_app
from app.geometry import canonical_hash
from app.vworld import VWorld

A, B = '4145010100100010001', '4145010100100010002'


def ring(x=0, y=0, w=20, h=10):
    return [[x,y], [x+w,y], [x+w,y+h], [x,y+h], [x,y]]


def poly(*rings):
    return {'type':'Polygon', 'coordinates':list(rings) or [ring()]}


def source(retention='USER_OWNED', data_class='SYNTHETIC_TEST'):
    return {'id':'owned', 'title':'SYNTHETIC_TEST square', 'provider':'직접 작성', 'reference':'local-test-geometry',
            'as_of':'2026-10-20', 'acquired_on':'2026-10-20', 'retention':retention,
            'rights_basis':'독립 산정 시험을 위해 직접 작성한 가상 좌표', 'data_class':data_class}


def payload(revision=2):
    return {'expected_revision':revision, 'coordinates':{'format':'PROJECTED_GEOMETRY_V1','crs':'EPSG:5186','unit':'m','axis_order':'xy','origin':[200000,550000]},
            'sources':[source()], 'parcels':[{'id':'a','pnu':A,'source_id':'owned','geometry':poly()}],
            'exclusions':[], 'roads':[], 'surrounding':[], 'project_scope_confirmed':True,
            'exclusions_status':'REVIEWED','roads_status':'REVIEWED','surrounding_status':'UNKNOWN',
            'change_reason':'SYNTHETIC_TEST known rectangle'}


def setup(tmp_path, ids=None, data_class='SYNTHETIC_TEST'):
    c=TestClient(create_app(tmp_path/'p02.db', VWorld('')))
    p=c.post('/api/projects',json={'name':'기하 시험', 'input_address':'합성도 예제시 가상로 123','data_class':data_class}).json()
    p=c.put('/api/projects/'+p['id'],json={'name':p['name'],'input_address':p['input_address'],'expected_revision':1,'selected_parcel_ids':ids or [A]}).json()
    return c,p


def post(c,p,data,save=False):
    return c.post(f'/api/projects/{p["id"]}/site/'+('versions' if save else 'preview'),json=data)


def test_known_square_and_separate_area_ledger(tmp_path):
    c,p=setup(tmp_path); d=payload(); d['parcels'][0].update(official_area_m2=198,official_area_reference='독립 장부 시험값')
    r=post(c,p,d); assert r.status_code==200,r.text
    data=r.json(); a=data['areas']
    for name in ['gis_parcel_sum_m2','gis_union_m2','boundary_m2']:
        assert a[name]==pytest.approx(200,abs=1e-7)
    assert a['official_parcel_total_m2']==198
    assert a['regulatory_site_area_m2'] is None and a['surrounding_m2'] is None
    assert a['duplicate_counted_area_m2']==0
    assert data['warnings'] and data['coordinate_check']['always_xy']
    assert data['actual_site_verified'] is False and data['regulatory_status']=='UNKNOWN'
    assert data['calculation']['format']=='PROJECTED_GEOMETRY_V1'
    assert data['calculation']['unit']=='m'
    assert data['unknown_reasons']['regulatory_site_area_m2']
    assert data['original_input']['parcels'][0]['geometry']==d['parcels'][0]['geometry']
    assert c.get(f'/api/projects/{p["id"]}/site/versions').json()==[]


def test_hole_concave_and_disconnected_parts(tmp_path):
    c,p=setup(tmp_path)
    cases=[(poly(ring(),ring(2,2,4,4)),184),
           (poly([[0,0],[20,0],[20,5],[5,5],[5,10],[0,10],[0,0]]),125),
           ({'type':'MultiPolygon','coordinates':[[ring()],[ring(30,0,10,10)]]},300)]
    for geometry,expected in cases:
        d=payload();d['parcels'][0]['geometry']=geometry
        r=post(c,p,d);assert r.status_code==200,r.text
        assert r.json()['areas']['boundary_m2']==pytest.approx(expected,abs=1e-7)
        restored=r.json()['display_geojson']
        assert restored['type']==geometry['type']
        if expected==184:assert len(restored['coordinates'])==2
        if expected==300:assert len(restored['coordinates'])==2


def test_overlaps_are_not_double_counted(tmp_path):
    c,p=setup(tmp_path,[A,B]);d=payload();d['parcels'].append({'id':'b','pnu':B,'source_id':'owned','geometry':poly(ring(10,0))})
    result=post(c,p,d).json();a=result['areas']
    assert a['gis_parcel_sum_m2']==pytest.approx(400)
    assert a['gis_union_m2']==pytest.approx(300)
    assert a['duplicate_counted_area_m2']==pytest.approx(100)
    assert any('중복' in text for text in result['warnings'])
    d['parcels'][1]['geometry']=poly()
    assert post(c,p,d).json()['areas']['boundary_m2']==pytest.approx(200)
    d['parcels'][1]['pnu']=A
    assert post(c,p,d).json()['code']=='SELECTION_MISMATCH'


def test_roads_exclusions_and_surrounding_separate(tmp_path):
    c,p=setup(tmp_path);d=payload()
    d['exclusions']=[{'id':'exclude','source_id':'owned','geometry':poly(ring(0,0,5,10))}]
    d['roads']=[{'id':'road','source_id':'owned','geometry':poly(ring(-2,0,4,10))}]
    d['surrounding']=[{'id':'surround','source_id':'owned','geometry':poly(ring(100,100,50,50))}]
    d['surrounding_status']='REVIEWED'
    result=post(c,p,d).json();a=result['areas']
    assert a['excluded_within_parcels_m2']==pytest.approx(50)
    assert a['exclusion_outside_parcels_m2']==pytest.approx(20)
    assert a['boundary_m2']==pytest.approx(150)
    assert a['surrounding_m2']==pytest.approx(2500)
    assert result['original_input']['roads'][0]['geometry']==d['roads'][0]['geometry']


@pytest.mark.parametrize('change', ['mm','swapped','geographic_meters','fake_geojson','geographic_private','foreign_area','origin_nan'])
def test_crs_units_axes_and_area_mismatch(tmp_path,change):
    c,p=setup(tmp_path);d=payload()
    if change=='mm':d['coordinates']['origin']=[200000000,550000000]
    elif change=='swapped':d['coordinates']['axis_order']='yx'
    elif change=='geographic_meters':d['coordinates']['crs']='EPSG:4326'
    elif change=='fake_geojson':d['coordinates']['format']='GEOJSON_WGS84'
    elif change=='geographic_private':d['coordinates'].update(format='GEOJSON_WGS84',crs='EPSG:4326',unit='degree',origin=[0,0])
    elif change=='foreign_area':d['coordinates'].update(format='GEOJSON_WGS84',crs='EPSG:4326',unit='degree',origin=[0,0]);d['parcels'][0]['geometry']=poly(ring(10,10,1,1))
    else:d['coordinates']['origin']=[None,550000]
    r=post(c,p,d);assert r.status_code==422,r.text


def test_wgs84_axis_order_roundtrip_and_large_rotated_origin(tmp_path):
    c,p=setup(tmp_path);d=payload()
    # Definition anchor: EPSG:5186 central meridian 127E, latitude origin 38N,
    # false easting/northing 200000m/600000m. Expected dimensions remain 20*10m.
    tr=Transformer.from_crs(5186,4326,always_xy=True)
    anchor=tr.transform(200000,600000)
    assert anchor==pytest.approx((127,38),abs=1e-8)
    d['coordinates'].update(format='GEOJSON_WGS84',crs='EPSG:4326',unit='degree',origin=[0,0])
    d['parcels'][0]['geometry']=poly([list(tr.transform(x+200000,y+550000)) for x,y in ring()])
    r=post(c,p,d);assert r.status_code==200,r.text
    assert r.json()['areas']['boundary_m2']==pytest.approx(200,abs=1e-5)
    assert r.json()['coordinate_check']['roundtrip_error']<1e-8
    d=payload();d['coordinates']['rotation_deg']=37
    r=post(c,p,d);assert r.status_code==200,r.text
    assert r.json()['areas']['boundary_m2']==pytest.approx(200,abs=1e-6)
    assert r.json()['coordinate_check']['roundtrip_error']<1e-4
    assert r.json()['local']['origin'][0]>190000
    d=payload();d['coordinates'].update(crs='EPSG:5179',origin=[1000000,2000000])
    assert post(c,p,d).status_code==200


@pytest.mark.parametrize('kind',['open','self_intersection','outside_hole','consecutive_duplicate','empty','point','nan','three_dimensional','boolean','extra_crs','overlapping_parts'])
def test_invalid_geometries_never_silently_repaired(tmp_path,kind):
    c,p=setup(tmp_path);d=payload();g=poly()
    if kind=='open':g=poly(ring()[:-1])
    elif kind=='self_intersection':g=poly([[0,0],[10,10],[10,0],[0,10],[0,0]])
    elif kind=='outside_hole':g=poly(ring(),ring(30,30,1,1))
    elif kind=='consecutive_duplicate':g['coordinates'][0].insert(1,[0,0])
    elif kind=='empty':g['coordinates']=[]
    elif kind=='point':g={'type':'Point','coordinates':[1,2]}
    elif kind=='nan':g['coordinates'][0][1][0]=None
    elif kind=='three_dimensional':g['coordinates'][0][1].append(0)
    elif kind=='boolean':g['coordinates'][0][1][0]=True
    elif kind=='extra_crs':g['crs']='EPSG:5186'
    elif kind=='overlapping_parts':g={'type':'MultiPolygon','coordinates':[[ring()],[ring(10,0)]]}
    d['parcels'][0]['geometry']=g
    r=post(c,p,d);assert r.status_code==422,r.text
    assert c.get('/api/projects/'+p['id']).json()['revision']==2


@pytest.mark.parametrize('retention',['TRANSIENT_ONLY','UNKNOWN'])
def test_retention_blocks_storage_without_caching(tmp_path,retention):
    c,p=setup(tmp_path);d=payload();d['sources'][0]['retention']=retention
    r=post(c,p,d);assert r.status_code==200 and not r.json()['retention']['can_persist']
    assert post(c,p,d,True).json()['code']=='RETENTION_BLOCKED'
    with sqlite3.connect(tmp_path/'p02.db') as db:assert db.execute('SELECT count(*) FROM site_versions').fetchone()[0]==0
    assert c.get('/api/projects/'+p['id']).json()['revision']==2


def test_source_and_actual_synthetic_separation(tmp_path):
    c,p=setup(tmp_path);d=payload();d['sources'][0]['provider']='VWorld'
    assert post(c,p,d).json()['code']=='RETENTION_BLOCKED'
    d=payload();d['sources'][0]['data_class']='REAL'
    assert post(c,p,d).json()['code']=='DATA_CLASS_MISMATCH'
    d=payload();d['sources'][0]['reference']='https://example.invalid/?key=DO-NOT-STORE'
    r=post(c,p,d);assert r.status_code==422 and 'DO-NOT-STORE' not in r.text
    d=payload();d['parcels'][0]['source_id']='missing'
    assert post(c,p,d).json()['code']=='SOURCE_MISMATCH'
    d=payload();d['parcels'][0]['official_area_m2']=100
    assert post(c,p,d).json()['code']=='OFFICIAL_AREA_SOURCE'


def test_immutable_versions_save_reopen_and_stale_inputs(tmp_path):
    c,p=setup(tmp_path);r=post(c,p,payload(),True);assert r.status_code==201,r.text
    data=r.json();saved=data['boundary'];assert saved['version']==1
    content=copy.deepcopy(saved);digest=content.pop('sha256');assert canonical_hash(content)==digest
    assert data['project']['site']['project_boundary']['format']=='PROJECTED_GEOMETRY_V1'
    assert data['project']['site']['site_area_m2'] is None
    reopened=TestClient(create_app(tmp_path/'p02.db',VWorld('')))
    assert reopened.get(f'/api/projects/{p["id"]}/site/versions/{saved["id"]}').json()==saved
    assert post(c,p,payload(),True).status_code==409
    # A name change preserves the input fingerprint/current geometry.
    upd={'name':'이름 변경','input_address':p['input_address'],'expected_revision':3,'selected_parcel_ids':[A]}
    assert c.put('/api/projects/'+p['id'],json=upd).json()['site']['boundary_is_current']
    upd.update(expected_revision=4,selected_parcel_ids=[B])
    changed=c.put('/api/projects/'+p['id'],json=upd).json()
    assert changed['site']['boundary_status']=='STALE' and changed['site']['project_boundary'] is None
    assert changed['site']['gis_boundary_area_m2'] is None
    assert changed['site']['boundary_version_id']==saved['id']
    assert c.get(f'/api/projects/{p["id"]}/site/versions/{saved["id"]}').json()==saved
    with sqlite3.connect(tmp_path/'p02.db') as db:
        with pytest.raises(sqlite3.IntegrityError):db.execute('UPDATE site_versions SET body=? WHERE id=?',('{}',saved['id']))
    assert c.delete(f'/api/projects/{p["id"]}/site/versions/{saved["id"]}').status_code==405


def test_scope_and_empty_lists_are_not_approved(tmp_path):
    c,p=setup(tmp_path);d=payload();d.update(project_scope_confirmed=False,roads_status='UNKNOWN',exclusions_status='UNKNOWN')
    result=post(c,p,d,True).json()
    assert result['boundary']['status']=='SCOPE_UNCONFIRMED'
    assert result['boundary']['areas']['excluded_within_parcels_m2'] is None
    assert result['boundary']['areas']['known_exclusion_intersection_m2']==0
    assert result['project']['site']['project_boundary'] is None
    d['expected_revision']=3;d['project_scope_confirmed']=True
    result=post(c,p,d,True).json()
    assert result['boundary']['status']=='CONDITIONAL_GEOMETRY'
    assert result['boundary']['version']==2
    assert result['project']['site']['project_boundary'] is None


def test_legacy_project_read_does_not_rewrite_database(tmp_path):
    path=tmp_path/'legacy.db';old={'id':'legacy','schema_version':'1.0','revision':1,'name':'old','input_address':'주소','site':{'selected_parcel_ids':[],'selection_status':'DRAFT','project_boundary':None,'site_area_m2':None,'calculation_crs':None,'unknown_reasons':{}},'stage':'P01'}
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE projects (id TEXT PRIMARY KEY, revision INTEGER NOT NULL, body TEXT NOT NULL)')
        original=json.dumps(old,ensure_ascii=False);db.execute('INSERT INTO projects VALUES (?,?,?)',('legacy',1,original))
    c=TestClient(create_app(path,VWorld('')));loaded=c.get('/api/projects/legacy').json()
    assert loaded['site']['boundary_status']=='NOT_CREATED' and loaded['data_class']=='REAL'
    with sqlite3.connect(path) as db:assert db.execute('SELECT body FROM projects').fetchone()[0]==original


def test_full_exclusion_and_excessive_body_rejected(tmp_path):
    c,p=setup(tmp_path);d=payload();d['exclusions']=[{'id':'all','source_id':'owned','geometry':poly()}]
    assert post(c,p,d).json()['code']=='EMPTY_BOUNDARY'
    assert c.post(f'/api/projects/{p["id"]}/site/preview',content=b' '*2_000_001).status_code==413


def test_scope_confirmation_persists_without_geometry_and_resets_on_input_change(tmp_path):
    c,p=setup(tmp_path)
    values={'name':p['name'],'input_address':p['input_address'],'expected_revision':2,'selected_parcel_ids':[A],'project_scope_confirmed':True}
    p=c.put('/api/projects/'+p['id'],json=values).json()
    assert p['site']['selection_status']=='SCOPE_CONFIRMED' and p['site']['project_boundary'] is None
    values.update(name='새 이름',expected_revision=3);values.pop('project_scope_confirmed')
    p=c.put('/api/projects/'+p['id'],json=values).json()
    assert p['site']['selection_status']=='SCOPE_CONFIRMED'
    values.update(expected_revision=4,selected_parcel_ids=[A,B])
    p=c.put('/api/projects/'+p['id'],json=values).json()
    assert p['site']['selection_status']=='DRAFT'
    values.update(expected_revision=5,selected_parcel_ids=[],project_scope_confirmed=True)
    assert c.put('/api/projects/'+p['id'],json=values).json()['code']=='SCOPE_WITHOUT_PARCELS'
