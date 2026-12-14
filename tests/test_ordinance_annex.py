"""Authored synthetic annex fixtures, not a persisted official source copy."""
import copy
import json

import httpx
import pytest

from app.law_sources import OfficialSources
from app.ordinance_annex import collect_boundary_annex, parse_boundary_rows
from app.vworld import ProviderError

SOURCE = dict(provider='ORDIN', record_id='101', title='합성시 건축 조례', issued_on='2026-01-02',
              effective_on='2026-01-02', article='제30조',
              body='제30조(대지 안의 공지) 건축선 및 인접 대지경계선의 거리는 별표 7과 같다.')


def table_text(*, html=False, urban=False, title='합성시 건축 조례'):
    """Synthetic distances deliberately differ from the observed live cities."""
    rows = []
    for i, heading in enumerate(['건축선으로부터 건축물까지 띄어야 하는 거리',
                                  '인접 대지경계선으로부터 건축물까지 띄어야 하는 거리'], 1):
        target = '마. 공동주택' + (' 다만, 상업지역의 자동식 소화설비 설치 공동주택은 제외한다.' if i == 2 else '')
        criteria = '아 파 트 : 4미터 이상<br>연립주택 : 2.5미터 이상<br>다세대주택 : 1.5미터 이상'
        if urban:
            criteria = criteria.replace('4미터 이상', '4미터 이상<br>단, 도시형생활주택(아파트형)은 2.5미터 이상')
        if html:
            row = '<table><tr><td>가. 전용주거지역의 건축물(공동주택 제외)</td><td>9미터 이상</td></tr>'
            row += '<tr><td colspan="2">'+target+'</td><td>'+criteria+'</td></tr></table>'
        else:
            row = '| 대상건축물 | 건축기준 |\n| --- | --- |\n| '+target+' | '+criteria+' |'
        rows.append(str(i)+'. '+heading+'\n\n'+row)
    return title+' - 대지안의 공지기준\n## [별표 7]\n\n'+'\n\n'.join(rows)+'\nRAW_SOURCE_SENTINEL'


class MCP:
    def __init__(self, text=None):
        self.text = text if text is not None else table_text()
        self.calls = []

    def call(self, name, arguments):
        self.calls.append((name, arguments))
        return self.text


def collector(*, text=None, mismatch=None):
    calls = []
    def remote(req):
        calls.append(req)
        assert req.url.scheme == 'https' and req.url.host == 'www.law.go.kr'
        assert set(req.url.params).issubset({'ordinSeq', 'bylSeq', 'section'})
        if req.url.path.endswith('ordinInfoP.do'):
            rid = '999' if mismatch == 'identity' else '101'
            day = '20250102' if mismatch == 'version' else '20260102'
            raw = f'<input id="ordinSeq" value="{rid}"><input id="ordinNm" value="합성시 건축 조례"><input id="ancYd" value="{day}">'
        elif req.url.path.endswith('ordinJoListTreeRInc.do'):
            assert req.url.params['ordinSeq'] == '101' and req.url.params['section'] == 'By'
            return httpx.Response(200, json=[
                dict(bylSeq='201', bylNo='0007', bylBrNo='02' if mismatch=='list' else '00',
                     bylClsNm='별표', bylTtl='대지안의 공지기준')])
        elif req.url.path.endswith('ordinBylContentsInfoR.do'):
            assert req.url.params['bylSeq'] == '201'
            raw = '<input id="hanFlSeq" value="301">RAW_ORIGINAL_SENTINEL'
        else:
            raise AssertionError(str(req.url))
        return httpx.Response(200, text=raw)
    mcp = MCP(text)
    return OfficialSources(transport=httpx.MockTransport(remote), mcp=mcp), calls, mcp


@pytest.mark.parametrize('html', [False, True])
@pytest.mark.parametrize('urban', [False, True])
def test_rows_keep_boundary_type_use_distances_and_qualifiers(html, urban):
    rows = parse_boundary_rows(table_text(html=html, urban=urban))
    assert len(rows) == (8 if urban else 6)
    assert {r['boundary_scope'] for r in rows} == {'BUILDING_LINE', 'ADJACENT_BOUNDARY'}
    apartment = [r for r in rows if r['use'] == '아파트']
    assert [r['distance_m'] for r in apartment] == [4, 4]
    assert '상업지역' in apartment[1]['conditions'][0]
    assert '제외한다' in apartment[1]['conditions'][0]
    assert all(r['applicability'] == 'UNKNOWN' and r['calculation_enabled'] is False for r in rows)
    if urban:
        assert '해당하지 않는' in apartment[0]['conditions'][1]
        assert all(r['distance_m'] == 2.5 for r in rows if r['use'] == '도시형생활주택(아파트형)')


def test_exact_original_link_does_not_falsely_bind_name_only_text_or_pick_generic_use():
    c, calls, m = collector()
    result = collect_boundary_annex(c, SOURCE, planned_use='공동주택')
    assert result['status'] == 'HOUSING_ROWS_IDENTIFIED_VERSION_REVIEW_REQUIRED'
    assert result['annex_id'] == '201' and result['annex_number'] == '7'
    assert result['reference'] == 'https://www.law.go.kr/LSW/ordinBylContentsInfoR.do?bylSeq=201'
    assert result['viewer_reference'].endswith('bylSeq=201&ordinSeq=101')
    assert result['original_file_reference'] == 'https://www.law.go.kr/LSW/flDownload.do?flSeq=301'
    assert result['original_link_status'] == 'EXACT_ORDINANCE_RECORD_LINKED'
    assert result['source']['reference'] == result['reference']
    assert result['source']['record_id'] == '101' and result['source']['annex_id'] == '201'
    assert result['text_version_binding'] == 'NOT_VERIFIED'
    assert result['selected_distance_m'] is None
    assert result['calculation_enabled'] is False and result['persistable'] is False
    assert 'MCP_ANNEX_VERSION_NOT_BOUND' in result['unresolved_reasons']
    assert len(calls) == 3 and m.calls == [('get_annexes', {'lawName':'합성시 건축 조례', 'annexNo':'7'})]
    assert len(result['text_sha256']) == 64
    assert 'RAW_SOURCE_SENTINEL' not in json.dumps(result, ensure_ascii=False)
    assert 'RAW_ORIGINAL_SENTINEL' not in json.dumps(result, ensure_ascii=False)


@pytest.mark.parametrize('failure,code', [('identity','ANNEX_ORDINANCE_IDENTITY'),
    ('version','ANNEX_ORDINANCE_VERSION'), ('list','ANNEX_ORIGINAL_LINK_MISSING')])
def test_wrong_original_version_or_list_never_calls_name_only_extractor(failure, code):
    c, calls, m = collector(mismatch=failure)
    result = collect_boundary_annex(c, SOURCE)
    assert not result['rows'] and not m.calls
    assert result['collection_errors'][0]['code'] == code
    assert result['calculation_enabled'] is False


@pytest.mark.parametrize('change', [lambda t:t.replace('다세대주택 : 1.5미터', '다세대주택 : 1.5센티미터'),
    lambda t:t.replace('2. 인접', '3. 인접'),
    lambda t:t.replace('마. 공동주택', '마. 판매시설'),
    lambda t:t.replace('아 파 트 : 4미터', '아 파 트 : -4미터')])
def test_changed_missing_or_unrecognized_table_never_uses_default_distance(change):
    with pytest.raises(ProviderError):
        parse_boundary_rows(change(table_text()))


@pytest.mark.parametrize('change', [lambda s:s.update(record_id='../101'),
    lambda s:s.update(provider='LAW'),lambda s:s.update(body='제30조(대지 안의 공지) 별표 7과 별표 8과 같다.'),
    lambda s:s.update(body='제30조(대지 안의 공지) 별표 7의2와 같다.')])
def test_invalid_or_ambiguous_source_never_requests_any_url(change):
    c, calls, m = collector()
    source = copy.deepcopy(SOURCE); change(source)
    result = collect_boundary_annex(c, source)
    assert result['collection_errors'] and not calls and not m.calls


def test_extractor_mismatch_and_no_extractor_keep_actionable_original_link():
    c, calls, m = collector(text=table_text(title='다른시 건축 조례'))
    bad = collect_boundary_annex(c, SOURCE)
    assert bad['status'] == 'ORIGINAL_ANNEX_LINKED' and not bad['rows']
    assert bad['collection_errors'][0]['code'] == 'ANNEX_EXTRACTED_IDENTITY'
    c.mcp = None
    missing = collect_boundary_annex(c, SOURCE)
    assert missing['original_file_reference'].endswith('flSeq=301') and not missing['rows']
    assert missing['collection_errors'][0]['code'] == 'ANNEX_TEXT_EXTRACTOR_UNAVAILABLE'


def test_unavailable_official_collector_returns_explicit_state_without_request():
    result = collect_boundary_annex(object(), SOURCE)
    assert result['collection_errors'][0]['code'] == 'ANNEX_OFFICIAL_COLLECTOR_UNAVAILABLE'
    assert result['rows'] == [] and result['calculation_enabled'] is False


@pytest.mark.parametrize('planned_use', ['업무시설', '단독주택', '공동주택, 업무시설'])
def test_non_housing_use_is_not_given_housing_rows_or_external_requests(planned_use):
    c, calls, m = collector()
    result = collect_boundary_annex(c, SOURCE, planned_use=planned_use)
    assert result['status'] == 'USE_NOT_SUPPORTED'
    assert result['rows'] == [] and not calls and not m.calls
    assert result['selected_distance_m'] is None and result['calculation_enabled'] is False
