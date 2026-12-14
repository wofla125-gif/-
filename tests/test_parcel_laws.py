"""Independent synthetic provider fixtures; never use user DB or persist upstream originals."""
import copy
import json
import sqlite3
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.law_sources import OfficialSources
from app.parcel_laws import parse_sheet, parse_zone, collect_materials, pnu_params, notice_queries
from app.regulations import SourceChoice, persistable_draft
from app.vworld import ProviderError, VWorld

A = '1130510100108372051'
B = '1130510100201080008'
C = '4145012300103370003'


def sheet(pnu=A, code='UQA121', empty=False):
    lot = ('산 ' if pnu[10] == '2' else '') + str(int(pnu[11:15])) + ('-'+str(int(pnu[15:])) if int(pnu[15:]) else '')
    zone = '' if empty else f"<a href=\"javascript:fn_lwLawDet('{pnu[:5]}','{code}','합성주거지역')\">자세히</a>"
    other = '' if empty else '해당 없음'
    return f'''<html><input id="pnu" name="pnu" value="{pnu}">
    <table><caption>토지이용계획 - 소재지, 지목, 면적 및 개별공시지가</caption>
    <tr><th>소재지</th><td>합성시 합성동 {lot}번지</td></tr>
    <tr><td><input name="present_class_val" value="대"></td><td id="present_area">1,234.5 ㎡</td></tr></table>
    <table><tr><td id="present_mark1">{zone}</td><td id="present_mark2">{other}</td><td id="present_mark3">{other}</td></tr></table>
    <div>NONPERSIST_SHEET_SENTINEL<script>const key='SYNTHETIC_KEY_SHOULD_NEVER_LEAVE_PARSER';</script></div></html>'''


ZONE = '''<span id="ArServiceManage"><strong class="font_red">합성주거지역</strong>
<p><span class="SPAN_JO_TITLE">합성법</span><span>제3조</span></p>
<span id="ArService_law"><p>제3조 합성 건폐율 45%. NONPERSIST_ZONE_SENTINEL</p></span></span>'''
NOTICE = '''<div class="gv_det"><table><thead><tr><th>합성주거지역 고시</th></tr></thead>
<tr><th>고시번호</th><td>시험 제1호</td></tr><tr><th>고시일</th><td>2026-10-25</td></tr>
<tr><td><div class="edit_view">높이 27미터 이하. NONPERSIST_NOTICE_SENTINEL</div></td></tr></table></div>'''


def provider(fail=None):
    seen = []

    def handle(request):
        seen.append(request)
        assert request.url.host == 'www.eum.go.kr'
        p = request.url.params
        if request.url.path.endswith('luLandDet.jsp'):
            if p['pnu'] == fail:
                return httpx.Response(503)
            assert p['mode'] == 'search' and p['selSido'] == p['pnu'][:2] and p['selSgg'] == p['pnu'][2:5]
            assert p['landGbn'] == p['pnu'][10]
            content = sheet(p['pnu'])
        elif request.url.path.endswith('lwLawDetContentsAjax.jsp'):
            assert p['carGbn'] == 'all' and p['AREA_CODE'].isdigit()
            content = ZONE
        elif request.url.path.endswith('gvGosiList.jsp'):
            # Form encoding is EUC-KR; the collector, not a browser-supplied title, derives this query.
            assert 'selSggCd=' in str(request.url)
            content = '<input name="zonenm"><table><tr><td>2026-10-25</td><td>제1호</td><td><a href="gvGosiDet.jsp?seq=701">합성주거지역 고시</a></td><td>합성시</td></tr></table>'
        elif request.url.path.endswith('gvGosiDet.jsp'):
            content = NOTICE
        else:
            raise AssertionError(request.url.path)
        return httpx.Response(200, content=content.encode('euc-kr'))

    return OfficialSources(transport=httpx.MockTransport(handle)), seen


def client(tmp_path):
    sources, seen = provider()
    db = tmp_path/'parcels.db'
    c = TestClient(create_app(db, VWorld(''), sources))
    p = c.post('/api/projects', json={'name': '합성 필지', 'input_address': '합성', 'data_class': 'SYNTHETIC_TEST'}).json()
    p = c.put('/api/projects/'+p['id'], json={'expected_revision': p['revision'], 'name': p['name'], 'input_address': p['input_address'], 'selected_parcel_ids': [A, B], 'project_scope_confirmed': True}).json()
    return c, p, db, seen


@pytest.mark.parametrize('pnu', [A, B, C])
def test_sheet_complete_request_and_visible_lot_identity(pnu):
    sources, seen = provider()
    result = sources.parcel_sheet(pnu)
    assert result['pnu'] == pnu and result['viewed_area_m2'] == '1234.5'
    assert result['status'] == 'SHEET_COLLECTED' and result['identity_status'] == 'PNU_AND_VISIBLE_LOT_MATCHED'
    assert result['legal_status'] == 'UNKNOWN' and not result['certificate_issued']
    assert result['retention'] == 'TRANSIENT_ONLY'
    assert 'SYNTHETIC_KEY' not in json.dumps(result) and 'NONPERSIST' not in json.dumps(result)
    assert seen[0].url.params['bobn'] == str(int(pnu[11:15]))


@pytest.mark.parametrize('change', ['pnu', 'lot', 'region', 'area', 'shape', 'stripped_links'])
def test_mismatch_and_changed_dom_fail_closed(change):
    t = sheet()
    if change == 'pnu': t = t.replace('value="'+A+'"', 'value="'+B+'"')
    elif change == 'lot': t = t.replace('837-2051번지', '838-2051번지')
    elif change == 'region': t = t.replace("'11305','UQA121'", "'41450','UQA121'")
    elif change == 'area': t = t.replace('1,234.5 ㎡', '')
    elif change == 'shape': t = t.replace('id="present_mark2"', 'id="changed"')
    else: t = t.replace("javascript:fn_lwLawDet", 'javascript:unknown')
    with pytest.raises(ProviderError): parse_sheet(t, A)


def test_empty_visible_address_is_distinct_from_wrong_parcel():
    with pytest.raises(ProviderError) as empty:
        parse_sheet(sheet().replace('합성시 합성동 837-2051번지',''), A)
    assert empty.value.code == 'EUM_SHEET_EMPTY'
    with pytest.raises(ProviderError) as wrong:
        parse_sheet(sheet(B).replace('합성시 합성동 산 108-8번지',''), A)
    assert wrong.value.code == 'EUM_PARCEL_MISMATCH'


@pytest.mark.parametrize('empty_field',['location','area'])
@pytest.mark.parametrize('retry_result',['complete','still_empty','other_pnu'])
def test_official_form_recovers_only_a_complete_matching_sheet(empty_field,retry_result):
    partial=sheet().replace('합성시 합성동 837-2051번지' if empty_field=='location' else '1,234.5 ㎡','')
    calls=[]
    def handle(request):
        calls.append(request.method)
        if request.method=='GET':
            assert request.url.params['pnu']==A
            return httpx.Response(200,content=partial.encode('cp949'))
        assert request.url.host=='www.eum.go.kr' and request.url.path.endswith('/luLandDet.jsp')
        assert parse_qs(request.content.decode())=={k:[v] for k,v in pnu_params(A).items()}
        response={'complete':sheet(),'still_empty':partial,'other_pnu':sheet(B)}[retry_result]
        return httpx.Response(200,content=response.encode('cp949'))
    collector=OfficialSources(transport=httpx.MockTransport(handle))
    if retry_result=='complete':
        result=collector.parcel_sheet(A)
        assert result['location']=='합성시 합성동 837-2051번지' and result['viewed_area_m2']=='1234.5'
    else:
        with pytest.raises(ProviderError) as err:collector.parcel_sheet(A)
        assert err.value.code==('EUM_SHEET_EMPTY' if retry_result=='still_empty' else 'EUM_PARCEL_MISMATCH')
    assert calls==['GET','POST']


def test_mismatched_first_response_never_triggers_a_retry():
    calls=[]
    def handle(request):
        calls.append(request.method)
        return httpx.Response(200,content=sheet(B).encode('cp949'))
    with pytest.raises(ProviderError) as err:OfficialSources(transport=httpx.MockTransport(handle)).parcel_sheet(A)
    assert err.value.code=='EUM_PARCEL_MISMATCH' and calls==['GET']


def test_empty_designations_partial_not_unregulated():
    result = parse_sheet(sheet(empty=True), A)
    assert result['status'] == 'SHEET_PARTIAL' and len(result['incomplete_groups']) == 3
    sources, _ = provider()
    result = collect_materials(sources, result, 'regulations')
    assert result['status'] == 'PARTIAL' and result['legal_status'] == 'UNKNOWN' and not result['groups']


@pytest.mark.parametrize('extra', [
    "<a href=\"javascript:fn_lwLawDetV2('11305','UQA430','추가구역')\">추가구역</a>",
    "<div id='live_layer_UQA430_2'>추가구역</div>",
    "<input name='mark_ucode' value='UQA430'>"])
def test_mixed_valid_and_unparsed_designation_not_silent_success(extra):
    text = sheet().replace('</td><td id="present_mark2">', extra+'</td><td id="present_mark2">')
    with pytest.raises(ProviderError): parse_sheet(text, A)


def test_other_notations_keep_qualifications_and_derive_queries():
    t = sheet().replace('<td id="present_mark3">해당 없음', '<td id="present_mark3">허가구역(대상: A, B, 지정기간: 2026~2027),비오톱1등급(저촉)')
    result = parse_sheet(t, A)
    assert len(result['designations']) == 3
    assert result['designations'][1]['name'] == '허가구역(대상: A, B, 지정기간: 2026~2027)'
    assert [q['query'] for q in notice_queries(result)] == ['합성주거지역', '허가구역', '비오톱1등급']


@pytest.mark.parametrize('pnu', ['x'*19, '1130510100308372051', '1130510100100000001', A+'0'])
def test_invalid_pnu_no_network(pnu):
    sources, seen = provider()
    with pytest.raises(ProviderError): sources.parcel_sheet(pnu)
    assert seen == []


def test_zone_body_really_collected_and_title_schema_required():
    d = parse_zone(ZONE, '11305:UQA121')
    assert 'NONPERSIST_ZONE_SENTINEL' in d['body'] and d['article_count'] == 1
    assert d['article_titles'] == ['합성법'] and d['original_law_status'] == 'MOLEG_ORIGINAL_NOT_FETCHED'
    for raw in ['<html>로그인</html>', ZONE.replace('ArService_law', 'changed'), ZONE.replace('SPAN_JO_TITLE', 'changed')]:
        with pytest.raises(ProviderError): parse_zone(raw, '11305:UQA121')


def test_materials_follows_parcel_codes_and_collects_notices_not_just_links():
    sources, seen = provider(); paper = sources.parcel_sheet(B)
    zone = collect_materials(sources, paper, 'regulations')['groups'][0]['sources'][0]
    assert zone['collection_status'] == 'EUM_PROVISIONS_COLLECTED'
    assert zone['candidates'][0]['value'] == '45' and 'body' not in zone
    assert zone['parcel_evidence'][0]['pnu'] == B
    notices = collect_materials(sources, paper, 'notices')
    notice = notices['groups'][0]['sources'][0]
    assert notice['collection_status'] == 'BODY_COLLECTED' and notice['candidates'][0]['value'] == '27'
    assert notice['parcel_evidence'][0]['method'] == 'DESIGNATION_REGION_SEARCH'
    assert notice['spatial_status'] == 'UNVERIFIED'
    assert any(r.url.path.endswith('gvGosiDet.jsp') for r in seen)


def test_each_parcel_read_failure_does_not_mutate_or_mix_db(tmp_path):
    c, p, db, _ = client(tmp_path)
    before = db.read_bytes()
    for pnu in [A, B]:
        a = c.get('/api/legal/parcels/'+pnu).json()
        b = c.get('/api/legal/parcels/'+pnu+'/materials').json()
        assert a['pnu'] == b['pnu'] == pnu
        assert b['groups'][0]['sources'][0]['parcel_evidence'][0]['pnu'] == pnu
    assert db.read_bytes() == before
    assert c.get('/api/projects/'+p['id']).json()['revision'] == p['revision']
    assert c.get('/api/legal/parcels/not-pnu').status_code == 422


def test_partial_material_failure_keeps_other_zones():
    sources, _ = provider(); original = sources.detail
    paper = parse_sheet(sheet().replace('</td><td id="present_mark2">', "<a href=\"javascript:fn_lwLawDet('11305','UQA430','다른지역')\">자세히</a></td><td id=\"present_mark2\">"), A)
    def detail(provider, rid):
        if rid.endswith('UQA430'): raise ProviderError('TEST_UPSTREAM', '합성 실패', 502)
        return original(provider, rid)
    sources.detail = detail
    result = collect_materials(sources, paper, 'regulations')
    assert result['status'] == 'PARTIAL' and [g['status'] for g in result['groups']] == ['COLLECTED', 'FETCH_FAILED']


def draft(p, sources):
    return dict(expected_revision=p['revision'], context={}, sources=sources, change_reason='필지 연결 합성 검수')


def test_draft_server_rechecks_provenance_and_persists_no_sheet_or_body(tmp_path):
    c, p, db, seen = client(tmp_path)
    choices = [dict(provider='EUM_ZONE', record_id='11305:UQA121', parcel_ids=[A, B]), dict(provider='EUM', record_id='701', parcel_ids=[A])]
    result = c.post(f'/api/projects/{p["id"]}/rules/drafts', json=draft(p, choices))
    assert result.status_code == 201, result.text
    d = result.json()['draft']
    assert {e['pnu'] for e in d['sources'][0]['parcel_evidence']} == {A, B}
    assert d['sources'][1]['parcel_evidence'][0]['method'] == 'DESIGNATION_REGION_SEARCH'
    assert all(r['value'] is None and r['status'] == 'UNKNOWN' for r in d['rules'])
    raw = db.read_bytes()
    assert not any(marker in raw for marker in [b'NONPERSIST', b'SYNTHETIC_KEY_SHOULD_NEVER', b'article_titles', b'viewed_area_m2'])
    tampered = copy.deepcopy(d);tampered['sources'][0]['parcel_evidence'][0]['body'] = 'NONPERSIST_RAW'
    assert persistable_draft(tampered) != tampered
    assert len([r for r in seen if r.url.path.endswith('luLandDet.jsp')]) == 2  # One per PNU in this request.


@pytest.mark.parametrize('source,code', [
    (dict(provider='EUM_ZONE',record_id='11305:UQA121',parcel_ids=[C]), 'LEGAL_PARCEL_SCOPE'),
    (dict(provider='EUM_ZONE',record_id='41450:UQA121',parcel_ids=[A]), 'LEGAL_PARCEL_SOURCE'),
    (dict(provider='EUM_ZONE',record_id='11305:UQA430',parcel_ids=[A]), 'LEGAL_PARCEL_SOURCE'),
    (dict(provider='EUM_ZONE',record_id='11305:UQA121'), 'LEGAL_PARCEL_SOURCE'),
    (dict(provider='EUM',record_id='999',parcel_ids=[A]), 'LEGAL_PARCEL_SOURCE')])
def test_forged_cross_parcel_association_cannot_be_persisted_as_linked(tmp_path, source, code):
    c, p, _, _ = client(tmp_path)
    result = c.post(f'/api/projects/{p["id"]}/rules/preview', json=draft(p,[source])).json()
    s = result['sources'][0]
    assert s['error_code'] == code and s['collection_status'] == 'FETCH_FAILED' and not s.get('parcel_evidence')


@pytest.mark.parametrize('provider,rid', [('EUM_ZONE','https://evil.test/a'), ('EUM_ZONE','11305:UQA121?key=x'), ('EUM','11305:UQA121'), ('LAW','1/../2')])
def test_no_caller_url_or_invalid_identifier(provider,rid):
    with pytest.raises(ValueError): SourceChoice(provider=provider,record_id=rid)


def test_parcel_provenance_roundtrips_export_resume_without_provider_content(tmp_path):
    import io, zipfile
    from app.export_store import ExportStore, ExportInput, ResumeInput
    c, p, db, _ = client(tmp_path)
    source = dict(provider='EUM_ZONE',record_id='11305:UQA121',parcel_ids=[A,B])
    saved = c.post(f'/api/projects/{p["id"]}/rules/drafts', json=draft(p,[source])).json()
    store = ExportStore(db)
    p = store.get(p['id']);archive = store.resume_archive(p['id'])
    exported = store.create_export(p['id'],ExportInput(expected_revision=p['revision']))['export']
    blob = store.export_bytes(p['id'],exported['id'])[0]
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        # Provider body can neither hide in the resume record nor leak into the report/ZIP files.
        assert not any(b'NONPERSIST' in z.read(n) for n in z.namelist())
        archived = json.loads(z.read('project-resume.json'))
    assert archived['tables'] == archive['tables']
    restored = ExportStore(tmp_path/'restored.db')
    restored.restore_archive(ResumeInput(archive=archived,expected_data_class='SYNTHETIC_TEST'))
    assert restored.rule_drafts(p['id'])[0]['sha256'] == saved['draft']['sha256']
    assert restored.rule_drafts(p['id'])[0]['sources'][0]['parcel_evidence'] == saved['draft']['sources'][0]['parcel_evidence']
    assert restored.get(p['id'])['regulatory_status'] == 'UNKNOWN'
    assert not restored.get(p['id'])['regulations']['is_current']


@pytest.mark.parametrize('provider', ['EUM_ZONE','eum_zone','EUM','LAW','ORDIN'])
def test_new_provider_raw_content_always_blocked_by_archive_privacy(provider):
    from app.project_archive import privacy
    from app.geometry import GeometryError
    with pytest.raises(GeometryError): privacy({'provider':provider,'body':'NONPERSIST'},'REAL')


def test_notice_work_is_bounded_deduplicated_and_partial_pages_visible():
    from app.law_sources import bibliography
    from threading import Lock
    paper=parse_sheet(sheet(),A)
    paper['designations']=[dict(code=None,name='합성구역'+str(i),group='OTHER_NOTATIONS',region=A[:5]) for i in range(21)]
    called=[];lock=Lock()
    class Bounded:
        def search(self,provider,query,page,region):
            assert page == 1 and region == A[:5]
            idx=int(query.removeprefix('합성구역'))
            return dict(items=[bibliography('EUM',str(100+idx*2+j),'합성 고시') for j in range(2)],status='CANDIDATES',has_more=idx==0)
        def detail(self,provider,rid):
            with lock:called.append(rid)
            return dict(bibliography(provider,rid,'합성 고시'),body='합성 본문',attachments=[],collection_status='BODY_COLLECTED',attachment_status='MISSING_OR_UNLISTED')
    result=collect_materials(Bounded(),paper,'notices')
    assert len(called)==len(set(called))==20
    assert result['status']=='PARTIAL' and result['unqueried_count']==1 and result['uncollected_notice_count']==20
    assert sum(s['collection_status']=='LISTED_NOT_FETCHED' for g in result['groups'] for s in g['sources'])==20


def test_mixed_national_and_local_landscape_codes_are_preserved():
    extra = "<div id='live_layer_ZA0105_2'><a href=\"javascript:fn_lwLawDet('11305','ZA0105','조망가로특화경관지구')\">자세히</a></div>"
    html=sheet().replace('</td><td id="present_mark2">',extra+'</td><td id="present_mark2">')
    assert [z['code'] for z in parse_sheet(html,A)['designations']]==['UQA121','ZA0105']
    assert parse_zone(ZONE,'11305:ZA0105')['record_id']=='11305:ZA0105'
    with pytest.raises(ProviderError):
        parse_sheet(html.replace("fn_lwLawDet('11305','ZA0105'", "fn_lwLawDet('41450','ZA0105'"),A)
