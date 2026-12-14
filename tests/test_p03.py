"""T-07..10: collection is not applicability, temporal history, immutable drafts, scenario math."""
import copy
import json
import sqlite3
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.law_sources import OfficialSources, parse_notice, parse_notice_list, parse_law, parse_law_list, xml_root
from app.regulations import RuleDraftInput, Scenario, scenario_result, extract_candidates
from app.vworld import ProviderError, VWorld
from app.geometry import GeometryError, canonical_hash


def xml(text):
    return text.encode('utf-8')


NOTICE = '''<div class="gv_det"><table><thead><tr><th>가상 지구단위계획 일부 변경</th></tr></thead>
<tr><th>고시번호</th><td>합성 제2026-1호</td></tr><tr><th>고시일</th><td>2026-10-20</td></tr>
<tr><th>담당기관</th><td>합성 기관</td></tr><tr><td><div class="edit_view">제4조 높이 20미터 이하. 부칙 경과조치 적용례. 원문 표식 NONPERSIST_BODY_SENTINEL</div></td></tr></table></div>'''
LAW = '''<법령><기본정보><법령명_한글>합성 법령</법령명_한글><시행일자>20270101</시행일자><공포일자>20261020</공포일자></기본정보>
<조문단위><조문제목>상한</조문제목><조문내용>제5조 건폐율 60퍼센트 이하, 용적률 200퍼센트 이하. 일부개정.</조문내용></조문단위><부칙내용>경과조치 적용례</부칙내용></법령>'''
ORDIN = '''<자치법규><자치법규명>합성 조례</자치법규명><시행일자>20261001</시행일자><공포일자>20260920</공포일자>
<조문><조제목>높이</조제목><조내용>제8조 높이 18미터 이하, 5층 이하.</조내용></조문><부칙내용>시행일 적용례</부칙내용></자치법규>'''


class SyntheticSources:
    configured = True

    def detail(self, provider, record_id):
        if record_id == '999':
            raise ProviderError('LEGAL_CONNECTION', '공식 자료 연결 실패', 502)
        if provider == 'EUM':
            return parse_notice(NOTICE, record_id)
        return parse_law(xml(ORDIN if provider == 'ORDIN' else LAW), provider, record_id)


def setup(tmp_path):
    c = TestClient(create_app(tmp_path/'p03.db', VWorld(''), SyntheticSources()))
    p = c.post('/api/projects', json={'name': '합성 법규 시험', 'input_address': '합성 주소', 'data_class': 'SYNTHETIC_TEST'}).json()
    return c, p


def draft(p):
    return {'expected_revision': p['revision'], 'context': {'reference_date': '2026-10-20', 'planned_use': '공동주택', 'approval_route': None},
            'sources': [{'provider': 'EUM', 'record_id': '1'}, {'provider': 'LAW', 'record_id': '2'}, {'provider': 'ORDIN', 'record_id': '3'}],
            'change_reason': 'SYNTHETIC_TEST evidence'}


def test_notice_missing_drawing_keeps_height_unknown(tmp_path):
    c, p = setup(tmp_path)
    r = c.post(f'/api/projects/{p["id"]}/rules/preview', json=draft(p))
    assert r.status_code == 200, r.text
    d = r.json()
    assert d['sources'][0]['attachment_status'] == 'MISSING_OR_UNLISTED'
    assert d['sources'][0]['candidates'][0]['value'] == '20'
    height = next(r for r in d['rules'] if r['metric'] == 'height_m')
    assert height['value'] is None and height['status'] == 'UNKNOWN' and height['candidate_count'] == 2
    assert not d['can_generate_suitable_actual_candidate']
    assert d['regulatory_status'] == 'UNKNOWN' and d['missing']


def test_future_effective_partial_amendment_transitions_retained(tmp_path):
    c, p = setup(tmp_path)
    result = c.post(f'/api/projects/{p["id"]}/rules/preview', json=draft(p)).json()
    law = next(s for s in result['sources'] if s['provider']=='LAW')
    ordin = next(s for s in result['sources'] if s['provider']=='ORDIN')
    assert law['temporal_status'] == 'FUTURE_EFFECTIVE'
    assert {'일부개정', '경과조치', '적용례'} <= set(law['history_flags'])
    assert law['history_status'] == 'CHAIN_NOT_VERIFIED'
    assert ordin['temporal_status'] == 'DATE_REACHED_SCOPE_UNVERIFIED'
    assert ordin['collection_status'] == 'BODY_COLLECTED'
    assert all(r['value'] is None and r['status'] == 'UNKNOWN' for r in result['rules'])


def test_no_sources_context_missing_or_restriction_text_never_passes(tmp_path):
    c, p = setup(tmp_path)
    data = draft(p); data.update(context={}, sources=[])
    d = c.post(f'/api/projects/{p["id"]}/rules/preview', json=data).json()
    assert len(d['missing']) >= 7 and d['context']['reference_date'] is None
    assert d['rules'][0]['status'] == 'UNKNOWN' and not d['can_generate_suitable_actual_candidate']
    # A mere excerpt cannot register a verified FAIL/PASS rule either.
    assert extract_candidates('공동주택 허용. 공동주택 금지.') == []


def test_only_bibliography_persists_and_versions_immutable(tmp_path):
    c, p = setup(tmp_path)
    data = draft(p)
    saved = c.post(f'/api/projects/{p["id"]}/rules/drafts', json=data)
    assert saved.status_code == 201, saved.text
    d = saved.json()['draft']; project = saved.json()['project']
    assert project['revision'] == 2 and project['regulatory_status'] == 'UNKNOWN'
    assert d['data_class'] == 'SYNTHETIC_TEST' and d['version'] == 1
    assert not any('candidates' in s or 'body' in s or 'attachments' in s for s in d['sources'])
    hashed = copy.deepcopy(d); digest = hashed.pop('sha256'); assert canonical_hash(hashed) == digest
    with sqlite3.connect(tmp_path/'p03.db') as db:
        raw = db.execute('SELECT body FROM rule_drafts').fetchone()[0]
        assert 'NONPERSIST_BODY_SENTINEL' not in raw and '20미터' not in raw
        for action in ['UPDATE rule_drafts SET body=body', 'DELETE FROM rule_drafts']:
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(action)
    # Stale revision must not perform a second write.
    assert c.post(f'/api/projects/{p["id"]}/rules/drafts', json=data).status_code == 409
    data['expected_revision'] = 2
    second = c.post(f'/api/projects/{p["id"]}/rules/drafts', json=data).json()['draft']
    assert second['id'] != d['id'] and second['version'] == 2
    assert len(c.get(f'/api/projects/{p["id"]}/rules/drafts').json()) == 2


def test_input_change_stale_name_only_retains(tmp_path):
    c, p = setup(tmp_path)
    saved = c.post(f'/api/projects/{p["id"]}/rules/drafts', json=draft(p)).json()
    p = saved['project']
    update = {'expected_revision': 2, 'name': '이름 변경', 'input_address': p['input_address'], 'selected_parcel_ids': []}
    p = c.put(f'/api/projects/{p["id"]}', json=update).json()
    assert p['regulations']['is_current']
    update.update(expected_revision=3, input_address='변경 주소')
    p = c.put(f'/api/projects/{p["id"]}', json=update).json()
    assert p['regulations']['status'] == 'STALE' and not p['regulations']['is_current']
    assert c.get(f'/api/projects/{p["id"]}/rules/drafts').json()[0]['sha256'] == saved['draft']['sha256']


def test_collection_failure_is_partial_not_empty_success(tmp_path):
    c, p = setup(tmp_path); data = draft(p); data['sources'][1]['record_id'] = '999'
    d = c.post(f'/api/projects/{p["id"]}/rules/preview', json=data).json()
    assert next(s for s in d['sources'] if s['provider']=='LAW')['collection_status'] == 'FETCH_FAILED'
    assert next(s for s in d['sources'] if s['provider']=='EUM')['collection_status'] != 'FETCH_FAILED'
    assert all(r['status'] == 'UNKNOWN' for r in d['rules'])


def test_project_changes_during_fetch_reject_snapshot(tmp_path):
    from app.store import ProjectStore
    store = ProjectStore(tmp_path/'p03.db')
    sources = SyntheticSources()
    c = TestClient(create_app(tmp_path/'p03.db', VWorld(''), sources))
    p = c.post('/api/projects', json={'name': '합성 경합', 'input_address': '합성', 'data_class': 'SYNTHETIC_TEST'}).json()
    original = sources.detail
    def concurrent(provider, record_id):
        from app.models import ProjectUpdate
        if store.get(p['id'])['revision'] == 1:
            store.update(p['id'], ProjectUpdate(name='다른 창', input_address='변경 주소', selected_parcel_ids=[], expected_revision=1))
        return original(provider, record_id)
    sources.detail = concurrent
    r = c.post(f'/api/projects/{p["id"]}/rules/drafts', json=draft(p))
    assert r.status_code == 409 and store.rule_drafts(p['id']) == []


def test_boundary_change_stales_draft_and_preserves_history(tmp_path):
    from test_p02 import payload, A
    c, p = setup(tmp_path)
    p = c.put(f'/api/projects/{p["id"]}', json={'name': p['name'], 'input_address': p['input_address'],
        'expected_revision': 1, 'selected_parcel_ids': [A], 'project_scope_confirmed': True}).json()
    saved = c.post(f'/api/projects/{p["id"]}/rules/drafts', json=draft(p)).json()
    boundary = c.post(f'/api/projects/{p["id"]}/site/versions', json=payload(revision=3))
    assert boundary.status_code == 201, boundary.text
    assert boundary.json()['project']['regulations']['status'] == 'STALE'
    assert c.get(f'/api/projects/{p["id"]}/rules/drafts').json()[0]['sha256'] == saved['draft']['sha256']


def test_duplicate_source_and_illegal_pass_overrides_rejected(tmp_path):
    c, p = setup(tmp_path); data = draft(p)
    data['sources'].append(data['sources'][0])
    assert c.post(f'/api/projects/{p["id"]}/rules/preview', json=data).status_code == 422
    data = draft(p); data['regulatory_status'] = 'PASS'
    assert c.post(f'/api/projects/{p["id"]}/rules/preview', json=data).status_code == 422


@pytest.mark.parametrize('provider,body', [('ORDIN', ORDIN), ('LAW', LAW)])
def test_official_body_schemas(provider, body):
    d = parse_law(xml(body), provider, '2')
    assert d['collection_status'] == 'BODY_COLLECTED'
    assert extract_candidates(d['body'])


def test_ordin_addenda_only_is_partial_body():
    d = parse_law(xml('<자치법규><자치법규명>합성</자치법규명><부칙내용>시행일 경과조치</부칙내용></자치법규>'), 'ORDIN', '3')
    assert d['collection_status'] == 'PARTIAL_BODY'


@pytest.mark.parametrize('provider,tag,idtag,nametag', [('LAW', 'law', '법령일련번호', '법령명한글'), ('ORDIN', 'ordin', '자치법규일련번호', '자치법규명')])
def test_xml_lists_paginate_and_strip_credential_links(provider, tag, idtag, nametag):
    raw = f'<Search><totalCnt>21</totalCnt><{tag}><{idtag}>1234</{idtag}><{nametag}>합성</{nametag}><공포일자>20261020</공포일자><시행일자>20270101</시행일자><상세링크>https://law.go.kr/?OC=TEST_SECRET</상세링크></{tag}></Search>'
    d = parse_law_list(xml(raw), provider, 1)
    assert d['has_more'] and d['items'][0]['effective_on'] == '2027-01-01'
    assert 'TEST_SECRET' not in json.dumps(d)
    assert not parse_law_list(xml('<Search><totalCnt>0</totalCnt></Search>'), provider, 1)['items']


@pytest.mark.parametrize('raw', [b'<html>login</html>', b'<!DOCTYPE a [<!ENTITY e "x">]><a>&e;</a>', '<a>문자</a>'.encode('utf-16'), b'<broken', b'a'*4000001], ids=['html', 'entity', 'utf16', 'malformed', 'oversize'])
def test_invalid_and_entity_xml_not_success(raw):
    with pytest.raises(ProviderError):
        if raw.startswith(b'<html>'):
            parse_law_list(raw, 'LAW', 1)
        else:
            xml_root(raw)


def test_eum_list_empty_and_schema_error_are_distinct():
    shell = '<input name="zonenm"><table>{}</table>'
    row = '<tr><td>2026-10-20</td><td>합성 1호</td><td><a href="gvGosiDet.jsp?seq=123" title="합성 초이">[변경] 합성</a></td><td>합성기관</td></tr>'
    d = parse_notice_list(shell.format(row), 1)
    assert d['items'][0]['record_id'] == '123' and d['items'][0]['title'] == '합성 초이'
    assert parse_notice_list(shell.format('<tr><td>데이터가 없습니다.</td></tr>'), 1)['status'] == 'NOT_FOUND'
    with pytest.raises(ProviderError):
        parse_notice_list(shell.format('서버 오류'), 1)
    with pytest.raises(ProviderError):
        parse_notice('<html>오류</html>', '123')


def test_listed_attachment_is_not_downloaded_or_spatially_verified():
    s = parse_notice(NOTICE.replace('</table>', '<tr><td><ul class="file_add"><li><a href="javascript:download(\'x\')">합성도면.pdf</a></li></ul></td></tr></table>'), '1')
    assert s['attachment_status'] == 'LISTED_NOT_FETCHED' and s['attachments'] == ['합성도면.pdf']


def test_missing_auth_and_timeout_sanitized(tmp_path):
    c = TestClient(create_app(tmp_path/'noauth.db', VWorld(''), OfficialSources()))
    r = c.get('/api/legal/search', params={'provider': 'LAW', 'q': '건축법'})
    assert r.status_code == 503 and r.json()['code'] == 'LAW_NOT_CONFIGURED'
    def fail(request):
        raise httpx.ConnectError('TEST_SECRET full url', request=request)
    c = TestClient(create_app(tmp_path/'timeout.db', VWorld(''), OfficialSources('TEST_SECRET', httpx.MockTransport(fail))))
    r = c.get('/api/legal/search', params={'provider': 'LAW', 'q': '건축법'})
    assert r.status_code == 502 and 'TEST_SECRET' not in r.text and 'full url' not in r.text


def test_fixed_origin_encoded_query_and_no_redirect_follow():
    seen = []
    def handle(request):
        seen.append(str(request.url))
        return httpx.Response(200, content='<input name="zonenm"><table><tr><td>데이터가 없습니다.</td></tr></table>'.encode('euc-kr'))
    s = OfficialSources(transport=httpx.MockTransport(handle))
    assert s.search('EUM', '초이', 2, '41450')['status'] == 'NOT_FOUND'
    assert '%C3%CA%C0%CC' in seen[0] and 'selSggCd=4145000000' in seen[0]
    redirect = OfficialSources('TEST_SECRET', httpx.MockTransport(lambda request: httpx.Response(302, headers={'Location': 'https://external.invalid/'})))
    with pytest.raises(ProviderError):
        redirect.search('LAW', '합성', 1)


@pytest.mark.parametrize('steps,expected', [
    ([('ADD_PERCENTAGE_POINTS', '20'), ('MULTIPLY', '1.1')], Decimal('242')),
    ([('MULTIPLY', '1.1'), ('ADD_PERCENTAGE_POINTS', '20')], Decimal('240'))])
def test_incentive_order_points_versus_multiplier_and_base_immutable(steps, expected):
    data = Scenario(base_far_pct='200', steps=[{'label': '합성', 'operation': op, 'value': val} for op, val in steps])
    before = data.model_dump_json()
    r = scenario_result(data)
    assert Decimal(r['result_far_pct']) == expected and data.model_dump_json() == before
    assert r['base_far_pct'] == '200' and r['status'] == 'HYPOTHETICAL_ONLY' and not r['legal_limit_changed']


def test_cap_exclusive_group_and_unknown_base():
    steps = [{'label': '합성', 'operation': 'ADD_PERCENTAGE_POINTS', 'value': '30', 'exclusive_group': 'A'}]
    r = scenario_result(Scenario(base_far_pct='200', assumed_cap_pct='220', steps=steps))
    assert r['result_far_pct'] == '220' and r['uncapped_far_pct'] == '230' and r['cap_applied']
    assert scenario_result(Scenario(steps=steps))['result_far_pct'] is None
    with pytest.raises(GeometryError) as error:
        scenario_result(Scenario(base_far_pct='200', steps=steps*2))
    assert error.value.code == 'INCENTIVE_EXCLUSIVE'


@pytest.mark.parametrize('value', ['NaN', 'Infinity', '-1'])
def test_nonfinite_negative_scenario_rejected(tmp_path, value):
    c, _ = setup(tmp_path)
    assert c.post('/api/legal/scenario', json={'base_far_pct': value}).status_code == 422


def test_general_new_construction_does_not_decide_permission_or_limits(tmp_path):
    c, p = setup(tmp_path)
    assert p['business_scope']['business_mode'] == 'GENERAL_NEW_CONSTRUCTION'
    assert p['business_scope']['special_business_incentives_in_initial_scope'] is False
    data = draft(p); data['context'] = {}
    d = c.post(f'/api/projects/{p["id"]}/rules/preview', json=data).json()
    assert d['context'] == {'business_mode': 'GENERAL_NEW_CONSTRUCTION', 'reference_date': None, 'planned_use': '공동주택', 'approval_route': None}
    assert d['business_scope']['decision_id'] == 'CHG-016'
    assert all(r['value'] is None and r['status'] == 'UNKNOWN' for r in d['rules'])
    assert not d['can_generate_suitable_actual_candidate']
    assert any('일반 신축 인허가 경로 미정' in text for text in d['missing'])


@pytest.mark.parametrize('mode', ['REDEVELOPMENT', 'RECONSTRUCTION', 'SMALL_SCALE_HOUSING_RENEWAL'])
def test_deferred_business_modes_cannot_be_selected_in_initial_app(tmp_path, mode):
    c, p = setup(tmp_path); data = draft(p); data['context']['business_mode'] = mode
    r = c.post(f'/api/projects/{p["id"]}/rules/drafts', json=data)
    assert r.status_code == 422
    assert c.get(f'/api/projects/{p["id"]}/rules/drafts').json() == []


def test_legacy_draft_stales_without_rewriting_immutable_history(tmp_path):
    c, p = setup(tmp_path)
    legacy = {'id': 'legacy-scope', 'project_id': p['id'], 'version': 1, 'policy_version': 'legal-draft-1',
              'context': {'reference_date': None, 'planned_use': None, 'approval_route': '이전 사업방식 검토'},
              'rules': [], 'sources': [], 'missing': ['미확정'], 'status': 'DRAFT_UNKNOWN'}
    legacy['sha256'] = canonical_hash(legacy)
    p['regulations'] = {'draft_id': legacy['id'], 'is_current': True, 'status': 'DRAFT_UNKNOWN', 'context': legacy['context']}
    p.pop('business_scope')
    with sqlite3.connect(tmp_path/'p03.db') as db:
        db.execute('INSERT INTO rule_drafts VALUES (?,?,?,?)', (legacy['id'], p['id'], 1, json.dumps(legacy)))
        db.execute('UPDATE projects SET body=? WHERE id=?', (json.dumps(p), p['id']))
    current = c.get(f'/api/projects/{p["id"]}').json()
    assert current['regulations']['status'] == 'STALE' and not current['regulations']['is_current']
    assert current['business_scope']['business_mode'] == 'GENERAL_NEW_CONSTRUCTION'
    assert c.get(f'/api/projects/{p["id"]}/rules/drafts').json()[0] == legacy
    with sqlite3.connect(tmp_path/'p03.db') as db:
        assert json.loads(db.execute('SELECT body FROM projects').fetchone()[0]) == p
