import copy
from app.separation_policy import resolve, REVIEWED_ON


def project(pnus):
    return {'site':{'selected_parcel_ids':pnus},'regulations':{'context':{}},
            'business_scope':{'business_mode':'GENERAL_NEW_CONSTRUCTION'}}


def test_jurisdiction_uses_selected_pnu_not_stale_address():
    p=project(['1174010600105450000']);p['input_address']='남양주시 연평리751'
    before=copy.deepcopy(p);r=resolve(p)
    assert r['daylight_height_ratio']==.5 and r['profile']=='SEOUL'
    assert r['legal_status']=='UNKNOWN' and not r['legal_scope_verified'] and p==before
    assert r['reference_date']==REVIEWED_ON and r['reference_date_origin']=='RESEARCH_SNAPSHOT'
    assert all(s['research_response_sha256'] for s in r['sources'])


def test_city_and_date_changes_invalidate_policy_hash():
    p=project(['4136010100100010001']);a=resolve(p)
    assert a['daylight_height_ratio']==1.
    p['site']['selected_parcel_ids']=['4145010100100010001'];b=resolve(p)
    assert b['daylight_height_ratio']==1. and b['sha256']!=a['sha256']
    p['regulations']['context']['reference_date']='2026-10-30'
    c=resolve(p);assert c['daylight_height_ratio'] is None and c['sha256']!=b['sha256']
    p['regulations']['context']['reference_date']='2025-01-01'
    assert resolve(p)['daylight_height_ratio'] is None


def test_unknown_or_mixed_areas_never_get_national_default():
    for pnus in ([],['2611010100100010001'],['1174010600105450000','4145010100100010001']):
        assert resolve(project(pnus))['daylight_height_ratio'] is None


def test_non_new_construction_does_not_reuse_profile():
    p=project(['1174010600105450000']);p['business_scope']['business_mode']='REDEVELOPMENT'
    assert resolve(p)['daylight_height_ratio'] is None
