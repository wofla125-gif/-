from app.plan_tracking import exact_lot_match, numeric_plan_candidates
from app.legal_resolution_service import plan_height_scenarios
from app.plan_tracking import sheet_plan_names, sheet_name_matches, collect_plan_trace
import pytest


def height_text_candidates(text):
    page = {'text': text, 'page': 7, 'text_sha256': 'synthetic-page-hash'}
    source = {'provider': 'EUM', 'record_id': '19', 'notice_number': '합성 고시',
              'reference': 'https://www.eum.go.kr/synthetic-test'}
    return numeric_plan_candidates([page], source, 'synthetic-document-hash', '합성시험계획')


@pytest.mark.parametrize(('text','matched'), [
    ('구리시 인창동 665-1: 최고높이 55m 이하', True),
    ('구리시 인창동 665-1: 최고층수 16층 이하', True),
    ('구리시 인창동 665-1\nA-2블록 최고높이 55m 이하', False),
    ('구리시 인창동 665-12: 최고높이 55m 이하', False),
    ('구리시 인창동 665-1 외 2필지: 최고높이 55m 이하', False),
    ('기정 구리시 인창동 665-1: 최고높이 55m 이하', False),
])
def test_only_the_explicit_matching_address_row_identifies_parcel_cap(text, matched):
    identity = dict(pnu='4131010300106650001', authority='구리시', locality='인창동', lot='665-1')
    page = dict(text=text, page=1, text_sha256='synthetic-page-hash')
    rows = numeric_plan_candidates([page], {}, 'synthetic-document-hash', identity=identity)
    assert rows
    assert any(row.get('address_row_pnu') == identity['pnu'] for row in rows) == matched


@pytest.mark.parametrize('text', [
    'A-1블록 최고높이 150m 이하\nA-2블록 최고높이 25m 이하',
    '최고높이: A-1블록 150m, A-2블록 25m',
    'A-1블록의 최고높이는 150m 이하로 한다.\nA-2블록의 최대높이는 25m 이내로 한다.',
    'A-1블록 높이 제한 150m 이하\nA-2블록 높이 상한 25m',
    '블록 최고높이(m)\nA-1 150\nA-2 25',
    '구분 | 최대높이(m)\nA-1 | 150 이하\nA-2 | 25m',
])
def test_block_heights_preserve_each_explicit_row_and_provenance(text):
    rows = height_text_candidates(text)
    heights = [row for row in rows if row['kind'] == 'height_m']
    assert [(r.get('plan_block'), r['value'], r['tier']) for r in heights] == [
        ('A-1', 150, 'DISTRICT_BLOCK_HEIGHT'), ('A-2', 25, 'DISTRICT_BLOCK_HEIGHT')]
    for row in heights:
        assert row['scope'] == 'DISTRICT_HEIGHT_PLAN'
        assert row['unit'] == 'm' and row['page'] == 7
        assert row['source']['record_id'] == '19'
        assert row['document_sha256'] == 'synthetic-document-hash'
        assert row['text_sha256'] == 'synthetic-page-hash'
        assert row['reference'].endswith('#page=7')
        assert row['clause'] and row['conditions']
        assert row['status'] == 'SOURCE_TEXT_CANDIDATE'
        assert row['applicability'] == 'UNKNOWN' and row['retention'] == 'TRANSIENT_ONLY'


def test_same_height_different_blocks_are_not_deduplicated_and_no_prose_echo():
    rows = height_text_candidates('A1블록 최고높이150m\nA2블록 최고높이150m')
    assert [(r.get('plan_block'), r['value']) for r in rows] == [('A1', 150), ('A2', 150)]


@pytest.mark.parametrize('text', [
    'A-1블록\n최고높이150m',
    'A-1블록 150m',
    'A-1블록 최고높이150m A-2블록25m',
    'A-1블록 및 A-2블록 최고높이150m',
    'A-1·A-2블록 최고높이150m',
    'A-1블록 A-2블록 최고높이150m',
    'A-1블록 150m 25m',
    'A-1블록 도로폭150m',
    'A-1블록 최고층수150층',
    'A-1블록 150m 40층\nA-2블록 25m 8층',
    '블록 최고높이(m) 최고층수\nA-1 150 40\nA-2 25 8',
    '블록 최고높이\nA-1 150\nA-2 25',
    '블록 최고높이(m)\n\nA-1 150',
    '블록 최고높이(m)\n기타 검토\nA-1 150',
    '블록 최고높이(m)\nA-1150',
    'A-1블록 일조 최고높이150m',
    'A-1블록 최고높이150mm',
])
def test_ambiguous_or_mixed_block_rows_never_get_a_block_binding(text):
    rows = height_text_candidates(text)
    assert not any(row.get('plan_block') or row['tier'] == 'DISTRICT_BLOCK_HEIGHT' for row in rows)


def test_ambiguous_height_can_remain_unbound_without_borrowing_a_nearby_block():
    rows = height_text_candidates('A-1블록\n최고높이150m\nA-2블록')
    assert len(rows) == 1 and rows[0]['value'] == 150
    assert rows[0]['tier'] == 'PROSE_VALUE' and 'plan_block' not in rows[0]
    assert rows[0]['clause'] == '최고높이150m'


def test_table_height_units_do_not_leak_to_next_page():
    pages = [dict(text='블록 최고높이(m)', page=1, text_sha256='one'),
             dict(text='A-1 150', page=2, text_sha256='two')]
    assert numeric_plan_candidates(pages, {}, 'synthetic-document-hash') == []


def test_block_height_parsing_keeps_floor_metric_and_daylight_separate():
    rows = height_text_candidates('A-1블록 최고높이150m\n높이계획 40층이하\n일조 최고높이25m')
    assert [(row['kind'], row['value']) for row in rows] == [('height_m', 150), ('max_floors', 40)]


@pytest.mark.parametrize('text', [
    '최고높이150m이상', '최고높이150m초과', '최고높이150m미만',
    '최고높이150m~180m', '최고높이150m/180m', '최고높이150~180m',
    '최고높이150m이하~180m', '최고높이150m/s',
    '최고높이150m²', '최고높이150m2', '최고높이150mm',
    '최고높이 >=150m', '최고높이 ≥150m',
    '일조 최고높이150m', '채광 최고높이150m', '정북 최고높이150m',
    '인동거리 최고높이150m', '사선제한 최고높이150m',
    '풍속 최고높이150m', '해발 최고높이150m',
    '일 조 최 고 높 이150m',
])
def test_generic_height_fallback_does_not_turn_other_metrics_or_ranges_into_caps(text):
    assert not any(row['kind'] == 'height_m' for row in height_text_candidates(text))


def test_two_column_table_keeps_original_cell_boundaries():
    rows = height_text_candidates('블록 최고높이(m)\nA-1 150\nA-2 25\nA-1150')
    assert [(row.get('plan_block'), row['value']) for row in rows] == [('A-1', 150), ('A-2', 25)]


def test_plan_lot_matched_with_its_district_and_whole_number():
    identity = {'authority': '합성구', 'locality': '시험동', 'lot': '320'}
    assert exact_lot_match('서울특별시 합성구 시험동 320번지 일대', identity)
    for text in ['합성구 시험동 320-1', '합성구 시험동 320 - 1', '합성구 시험동 3200',
                 '합성구 고시와 다른구 시험동 320']:
        assert not exact_lot_match(text, identity)


def test_height_budget_uses_one_plan_row_and_keeps_conditional_tier_separate():
    page = {'text': '건축시설계획 건폐율(%) 용적률(%) 높이(m)(최고층수) 정비계획 법적상한 '
                    '30이하 247.8이하 299.7이하 101이하/32층이하',
            'page':4, 'text_sha256':'pagehash'}
    source = {'provider':'EUM','record_id':'19','notice_number':'합성 고시','reference':'https://www.eum.go.kr'}
    rows = numeric_plan_candidates([page],source,'filehash','시험계획')
    assert {r['tier']:r['value'] for r in rows if r['kind']=='far_pct'} == {
        'MAINTENANCE_PLAN':247.8, 'CONDITIONAL_LEGAL_UPPER':299.7}
    parcel = {'plan_trace':{'numeric_candidates':rows}}
    result=plan_height_scenarios(parcel)
    assert len(result)==1 and max(r['body_storeys'] for r in result[0]['budget']['rows'])==32
    next(r for r in rows if r['kind']=='max_floors')['document_sha256']='differentfile'
    assert not plan_height_scenarios(parcel)


def test_current_sheet_plan_name_finds_notice_without_inventing_lot_match():
    pnu='4131010300106650001'
    sheet={'pnu':pnu,'returned_pnu':pnu,'location':'경기도 구리시 인창동 665-1',
           'designations':[{'code':'UQQ310','name':'제1종지구단위계획구역(인창1지구)'}]}
    class Collector:
        queries=[]
        def search(self,provider,query,page,region):
            self.queries.append(query)
            return {'items':[{'provider':'EUM','record_id':rid,'title':title}
                for rid,title in [('1','도시관리계획(인창1지구 지구단위계획) 결정'),
                                  ('2','도시관리계획(인창12지구 지구단위계획) 결정')]],'has_more':False}
        def detail(self,provider,rid):
            name='인창1' if rid=='1' else '인창12'
            return {'provider':'EUM','record_id':rid,'title':f'도시관리계획({name}지구 지구단위계획) 결정',
                'issued_on':'2025-01-01','body':'대표 지번만 기재된 합성 고시','attachment_links':[]}
    collector=Collector();result=collect_plan_trace(collector,sheet,as_of='2026-11-04')
    assert collector.queries[0]=='인창1지구'
    assert [s['record_id'] for s in result['sources']]==['1']
    assert result['sources'][0]['plan_trace']['association']=='CURRENT_SHEET_PLAN_NAME'
    assert not result['sources'][0]['plan_trace']['exact_lot_matched']
    assert result['engine_applied'] is False and result['legal_status']=='UNKNOWN'
    assert result['numeric_candidates']==[]


def test_sheet_plan_name_requires_actual_named_designation():
    for name in ['제3종일반주거지역(합성지구)','지구단위계획구역(해제지구)',
                 '지구단위계획구역(2025-01-01)','재정비촉진지구']:
        assert not sheet_plan_names({'designations':[{'name':name}]})
    assert sheet_name_matches('인창1지구','계획(인창1지구단위계획)')
    assert not sheet_name_matches('인창1지구','계획(인창12지구단위계획)')
    assert not sheet_name_matches('인창1지구','계획(인창2지구 지구단위계획)')


def test_tracks_notice_numbers_from_pdf_and_followup_body(monkeypatch):
    from app import plan_tracking
    pnu = '4131010300106650001'
    site = dict(pnu=pnu, returned_pnu=pnu, location='경기도 구리시 인창동 665-1',
                designations=[{'name':'지구단위계획구역(인창1지구)'}])
    queries = []
    class Collector:
        def search(self, provider, query, page, region):
            queries.append(query)
            rid = {'인창1지구':'1', '2024-2':'2', '2023-3':'3'}.get(query)
            items = [dict(provider='EUM', record_id=rid, title='결정 고시')] if rid else []
            if rid == '1':
                items[0]['title'] = '인창1지구 지구단위계획'
            return dict(items=items, has_more=False, status='CANDIDATES' if items else 'NOT_FOUND')

        def detail(self, provider, rid):
            return dict(provider='EUM', record_id=rid, title='인창1지구 지구단위계획 결정',
                        issued_on='2025-01-01',
                        notice_number={'1':'제2025-1호','2':'제2024-2호','3':'제2023-3호'}[rid],
                        body='경기도 구리시 인창동 665-1 '+{'1':'고시 본문','2':'제2023-3호','3':'최고층수 15층 이하'}[rid],
                        reference='https://www.eum.go.kr/web/gs/gv/gvGosiDet.jsp?seq='+rid,
                        attachment_links=[{'attachment_index':0}] if rid=='1' else [])

        def notice_attachment(self, rid, index):
            return dict(bytes=b'synthetic', label='합성 PDF')

    monkeypatch.setattr(plan_tracking, 'extract_notice_pdf', lambda *a,**k:
        dict(status='PDF_TEXT_COLLECTED', pages=[{'text':'구리시 고시 제2024-2호'}],
             text_complete=True, numeric_candidates=[]))
    result = collect_plan_trace(Collector(),site,as_of='2026-11-18')
    assert queries[-2:] == ['2024-2', '2023-3']
    assert result['missing_cited_notice_numbers'] == []
    assert result['collection_coverage']['height_notice_search_complete']
    assert any(r['kind']=='max_floors' and r['value']==15 and r['page'] is None
               for r in result['numeric_candidates'])
