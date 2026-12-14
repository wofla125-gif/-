from copy import deepcopy
from datetime import date

import pytest

from app.height_source_check import check_height_lead, eum_notice_id
from app.law_sources import public_url


URL = 'https://www.eum.go.kr/web/gs/gv/gvGosiDet.jsp?seq=629630'
MATCH = 'LOCAL_SOURCE_MATCH'
REVIEW = 'SOURCE_REVIEW_REQUIRED'


def lead(**changes):
    return {'url': URL, 'page': 11, 'block': 'A-2', 'kind': 'height_m', 'value': 91.5, **changes}


def candidate(**changes):
    return {'source': {'reference': URL, 'issued_on': '2025-12-31'},
            'document_sha256': 'a' * 64, 'page': 11, 'plan_block': 'A-2',
            'kind': 'height_m', 'value': 91.5, 'unit': 'm',
            'scope': 'DISTRICT_HEIGHT_PLAN', 'tier': 'DISTRICT_BLOCK_HEIGHT',
            'clause': 'A-2블록 최고높이 91.5m 이하', **changes}


def check(item=None, rows=None, as_of='2026-11-05'):
    return check_height_lead(lead() if item is None else item,
                             [candidate()] if rows is None else rows, as_of=as_of)


def test_exact_source_match_only_and_inputs_unchanged():
    item, rows = lead(), [candidate()]
    original = deepcopy((item, rows))
    assert check(item, rows) == MATCH
    assert (item, rows) == original
    assert check(as_of=date(2025, 12, 31)) == MATCH
    assert check(rows=[candidate(), candidate()]) == MATCH


@pytest.mark.parametrize('block', ['a-2 블록', 'A－2블럭', 'A–2 BLOCK'])
def test_block_suffixes_and_typographic_dashes(block):
    assert check(lead(block=block)) == MATCH


def test_only_fragments_and_known_tracking_removed():
    assert check(lead(url=URL+'&utm_source=chatgpt.com#page=11')) == MATCH
    assert check(lead(url=URL+'&download=other')) == REVIEW
    assert check(lead(url=URL.replace('629630', '629631'))) == REVIEW
    assert check(lead(url=URL.replace('https:', 'http:'))) == REVIEW


@pytest.mark.parametrize('url', [
    'https://www.eum.go.kr.evil.test/web/gs/gv/gvGosiDet.jsp?seq=629630',
    'https://www.eum.go.kr@evil.test/a.pdf',
    'https://evil.test@www.eum.go.kr/web/gs/gv/gvGosiDet.jsp?seq=629630',
    'https://www.eum.go.kr:443/web/gs/gv/gvGosiDet.jsp?seq=629630',
    '//www.eum.go.kr/web/gs/gv/gvGosiDet.jsp?seq=629630',
    'https://127.0.0.1/a.pdf', 'file:///C:/a.pdf', URL+'\n',
    'https://evilgo.kr/a.pdf', 'https://www.eum.go.kr\\@evil.test/a.pdf',
])
def test_official_looking_or_unsafe_urls_do_not_match(url):
    row = candidate(source={'reference': url, 'issued_on': '2025-12-31'})
    assert check(lead(url=url), [row]) == REVIEW


@pytest.mark.parametrize('changes', [
    {'page': None}, {'page': True}, {'page': '11'}, {'page': 10},
    {'block': None}, {'block': 'A-20'}, {'block': 'A2'},
    {'kind': 'altitude_m'}, {'kind': 'source_only'}, {'value': None},
    {'value': True}, {'value': '91.5'}, {'value': 91.5000001},
    {'value': float('nan')}, {'value': float('inf')}, {'value': 0},
])
def test_lead_must_identify_exact_height_or_storeys(changes):
    assert check(lead(**changes)) == REVIEW


@pytest.mark.parametrize('changes', [
    {'unit': 'storeys'}, {'unit': 'M'}, {'unit': None}, {'page': 12},
    {'plan_block': None}, {'document_sha256': None}, {'document_sha256': 'changed'},
    {'tier': None}, {'scope': None}, {'value': 91.5000001},
    {'clause': '평균높이 91.5m'}, {'clause': '해발 91.5m'},
    {'clause': '기정 80m 변경 91.5m'}, {'tier': 'AVERAGE'},
])
def test_independent_candidate_requires_exact_unambiguous_identity(changes):
    assert check(rows=[candidate(**changes)]) == REVIEW


@pytest.mark.parametrize('issued,as_of', [
    ('2025-12-31', '2025-12-30'), (None, '2026-11-05'),
    ('2025-99-01', '2026-11-05'), ('2025-12-31', None),
    ('2025-12-31', 'invalid'),
])
def test_unknown_or_future_dates_do_not_match(issued, as_of):
    assert check(rows=[candidate(source={'reference': URL, 'issued_on': issued})], as_of=as_of) == REVIEW


@pytest.mark.parametrize('other', [
    {'value': 100}, {'value': 100, 'page': 12},
    {'tier': 'OTHER_UPPER'}, {'scope': 'OTHER_SCOPE'},
    {'document_sha256': 'b'*64}, {'unit': None},
    {'source': {'reference': URL, 'issued_on': '2026-12-31'}},
])
def test_competing_same_block_rows_cannot_be_resolved_by_exact_number(other):
    assert check(rows=[candidate(), candidate(**other)]) == REVIEW


def test_unrelated_block_or_kind_does_not_create_false_conflict():
    assert check(rows=[candidate(), candidate(plan_block='A-3', value=120),
                       candidate(kind='max_floors', value=29, unit='storeys')]) == MATCH


def test_floor_values_require_exact_kind_unit_and_integer():
    item = lead(kind='max_floors', value=29)
    row = candidate(kind='max_floors', value=29, unit='storeys', clause='A-2블록 최고층수 29층 이하')
    assert check(item, [row]) == MATCH
    assert check(lead(kind='height_m', value=29), [row]) == REVIEW
    assert check(lead(kind='max_floors', value=29.5), [dict(row, value=29.5)]) == REVIEW


def test_conflicting_candidate_reference_and_bibliography_rejected():
    assert check(rows=[candidate(reference=URL+'#page=11')]) == MATCH
    assert check(rows=[candidate(reference=URL+'&attachment=2')]) == REVIEW


def test_eum_id_is_repo_canonical_notice_route():
    assert eum_notice_id(public_url('EUM', '629630')) == '629630'
    assert eum_notice_id(URL+'&utm_source=chatgpt#page=11') == '629630'


@pytest.mark.parametrize('url', [
    URL+'&seq=1', URL+'&other=2', URL.replace('seq=', 'id='),
    URL.replace('seq=629630', 'seq=-1'), URL.replace('seq=629630', 'seq='),
    URL.replace('gvGosiDet.jsp', 'gvGosiList.jsp'),
    URL.replace('www.eum.go.kr', 'www.eum.go.kr.evil.test'),
    URL.replace('www.eum.go.kr', 'other.go.kr'),
    URL.replace('https://', 'https://evil.test@'),
    'https://www.eum.go.kr/web/FileDownload.do?seq=629630', None,
])
def test_eum_id_rejects_other_routes_ambiguous_parameters_and_hosts(url):
    assert eum_notice_id(url) is None


def test_gpt_issue_date_and_notice_number_must_match_if_supplied():
    row = candidate(source={'reference': URL, 'issued_on': '2025-12-31',
                            'notice_number': '서울특별시고시 제2025-123호'})
    assert check(lead(issued_on='2025-12-31', notice_number='서울특별시 고시 제2025-123호'), [row]) == MATCH
    assert check(lead(issued_on='2025-12-30'), [row]) == REVIEW
    assert check(lead(issued_on='invalid'), [row]) == REVIEW
    assert check(lead(notice_number='서울특별시고시 제2025-124호'), [row]) == REVIEW
    assert check(lead(notice_number='가공 고시 제2025-999호'), [candidate()]) == REVIEW


PDF_URL = 'https://event.seoul.go.kr/snews/data/CN_MST/new_notice.pdf'
PDF_TEXT = '''서울특별시고시 제2025-123호
합성 지구단위계획 결정
2025년 12월 31일 서울특별시장
서울특별시 동대문구 휘경동 372
A-2블록 최고높이 91.5m 이하'''


def pdf_parcel(**changes):
    return {'pnu': '1123010900103720000', 'returned_pnu': '1123010900103720000',
            'location': '서울특별시 동대문구 휘경동 372',
            'identity_status': 'PNU_AND_VISIBLE_LOT_MATCHED', **changes}


def pdf_lead(**changes):
    return lead(url=PDF_URL, page=2, **changes)


def linked(monkeypatch, *, text=PDF_TEXT, items=None, sheet=None, as_of='2026-11-05', fetch=None):
    from app import height_source_check as module

    monkeypatch.setattr(module, '_direct_pdf_pages', lambda raw, selected: [
        {'page': selected, 'text': text, 'text_sha256': 'a'*64}])
    return module.collect_linked_pdf_candidates(
        [pdf_lead()] if items is None else items, pdf_parcel() if sheet is None else sheet,
        as_of, fetch=fetch or (lambda url: b'%PDF-synthetic-unretained'))


def test_new_direct_pdf_reuses_independent_numeric_recognizer(monkeypatch):
    rows = linked(monkeypatch)
    assert len(rows) == 1 and rows[0]['value'] == 91.5
    assert rows[0]['source']['issued_on'] == '2025-12-31'
    assert rows[0]['source']['notice_number'] == '서울특별시고시 제2025-123호'
    assert rows[0]['applicability'] == 'UNKNOWN'
    assert rows[0]['retention'] == 'TRANSIENT_ONLY'
    assert check_height_lead(pdf_lead(), rows, as_of='2026-11-05') == MATCH


def test_adjacent_notice_cannot_supply_the_value(monkeypatch):
    cap = 'A-2블록 최고높이 91.5m 이하'
    just_road = PDF_TEXT.replace(cap, '도로선만 변경')
    assert linked(monkeypatch, text=cap+'\n'+just_road) == []
    assert linked(monkeypatch, text=just_road+'\n동대문구 공고 제2025-77호\n'+cap) == []


def test_name_match_is_confined_to_exact_plan_in_notice_title(monkeypatch):
    parcel = pdf_parcel(designations=[{'name':'지구단위계획구역(합성지구)'}])
    other_lot = PDF_TEXT.replace('휘경동 372', '휘경동 501')
    good = other_lot.replace('합성 지구단위계획 결정','합성지구 지구단위계획 결정')
    assert linked(monkeypatch, text=good, sheet=parcel)
    assert linked(monkeypatch, text=good.replace('합성지구 ', '새합성지구 '), sheet=parcel) == []
    assert linked(monkeypatch, text=other_lot+'\n참고 사업: 합성지구', sheet=parcel) == []


@pytest.mark.parametrize('before,after', [
    ('서울특별시고시 제2025-123호', '과거 제2025-123호 참고'),
    ('2025년 12월 31일 서울특별시장', '2025년 12월 31일'),
    ('2025년 12월 31일 서울특별시장', ''),
    ('2025년 12월 31일 서울특별시장', '2027년 12월 31일 서울특별시장'),
    ('휘경동 372', '휘경동 372-1'), ('동대문구 휘경동 372', '중랑구 휘경동 372'),
    ('A-2블록 최고높이 91.5m 이하', 'A-2블록 평균높이 91.5m 이하'),
    ('A-2블록 최고높이 91.5m 이하', 'A-2블록 표고 91.5m 이하'),
    ('A-2블록 최고높이 91.5m 이하', 'A-3블록 최고높이 91.5m 이하'),
    ('A-2블록 최고높이 91.5m 이하', 'A-2블록\n최고높이 91.5m 이하'),
    ('A-2블록 최고높이 91.5m 이하', 'A-2블록 최고높이 91.5m 이하\nA-2블록 최고높이 100m 이하'),
])
def test_new_pdf_needs_own_notice_signing_date_exact_parcel_and_maximum(monkeypatch, before, after):
    assert linked(monkeypatch, text=PDF_TEXT.replace(before, after)) == []


def test_cover_date_or_other_notice_date_not_borrowed(monkeypatch):
    text = PDF_TEXT.replace('2025년 12월 31일 서울특별시장', '')
    assert linked(monkeypatch, text='2025년 12월 31일 서울특별시장\n'+text) == []
    assert linked(monkeypatch, text=text+'\n서울특별시고시 제2025-124호\n2025년 12월 31일 서울특별시장') == []


def test_unreviewed_publishers_bad_dates_or_incomplete_identity_never_fetch(monkeypatch):
    for url in [PDF_URL.replace('event.seoul.go.kr', 'other.go.kr'),
                PDF_URL.replace('https:', 'http:'), PDF_URL+'?redirect=1',
                PDF_URL.replace('/snews/data/CN_MST/', '/other/'),
                PDF_URL.replace('event.seoul.go.kr', 'event.seoul.go.kr.evil.test')]:
        assert linked(monkeypatch, items=[lead(url=url, page=2)], fetch=lambda url: pytest.fail('fetched untrusted')) == []
    assert linked(monkeypatch, as_of=None, fetch=lambda url: pytest.fail('invalid date fetched')) == []
    assert linked(monkeypatch, sheet=pdf_parcel(identity_status='UNKNOWN'),
                  fetch=lambda url: pytest.fail('unverified parcel fetched')) == []


def test_two_documents_maximum_and_one_selected_page_each(monkeypatch):
    seen = []
    items = [lead(url=PDF_URL.replace('new_notice', str(i)), page=2) for i in range(4)]
    items.append(lead(url=items[0]['url'], page=99))
    rows = linked(monkeypatch, items=items, fetch=lambda url: seen.append(url) or b'%PDF-fake')
    assert len(seen) == 2 and len(rows) == 2
    assert all(row['page'] == 2 for row in rows)


def test_direct_pdf_collector_failure_is_a_review_failure(monkeypatch):
    def failure(url):
        raise ValueError('offline/parser failure')

    assert linked(monkeypatch, fetch=failure) == []


@pytest.mark.parametrize('status,content_type,body', [
    (302, 'application/pdf', b'%PDF-fake'),
    (200, 'text/html', b'<html>login</html>'),
    (200, 'application/pdf', b'<html>login</html>'),
    (200, 'application/pdf', b'%PDF-'+b'x'*8_000_000),
], ids=['redirect', 'html-type', 'html-body', 'byte-overflow'])
def test_direct_downloader_rejects_redirects_html_and_byte_overflow(monkeypatch, status, content_type, body):
    import httpx
    from app import height_source_check as module

    original_client = httpx.Client
    seen = []
    def response(request):
        seen.append(str(request.url))
        return httpx.Response(status, headers={'content-type': content_type,
                                             'location': 'https://evil.test/next.pdf'}, content=body)
    monkeypatch.setattr(httpx, 'Client', lambda **kwargs: original_client(
        **kwargs, transport=httpx.MockTransport(response)))
    with pytest.raises(ValueError):
        module._download_direct_pdf(PDF_URL)
    assert seen == [PDF_URL]


def test_actual_pdf_reader_handles_selected_page_and_rejects_nonpdf_or_unbounded_pages():
    from io import BytesIO
    from pypdf import PdfWriter
    from app.height_source_check import _direct_pdf_pages

    writer, output = PdfWriter(), BytesIO()
    for _ in range(4):
        writer.add_blank_page(width=100, height=100)
    writer.write(output)
    assert [page['page'] for page in _direct_pdf_pages(output.getvalue(), 4)] == [1, 2, 3, 4]
    with pytest.raises(ValueError):
        _direct_pdf_pages(output.getvalue(), 5)
    with pytest.raises(ValueError):
        _direct_pdf_pages(b'<html>not PDF</html>', 1)
