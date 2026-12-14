import httpx
import pytest

from app import site_plan_height_reference as gazette
from datetime import date


def parcel(**changes):
    return {
        'pnu': gazette.PNU, 'returned_pnu': gazette.PNU,
        'location': '서울특별시 동대문구 휘경동 372',
        'identity_status': 'PNU_AND_VISIBLE_LOT_MATCHED', **changes,
    }


@pytest.mark.parametrize('changes,as_of', [
    ({'returned_pnu': 'other'}, '2026-11-05'),
    ({'pnu': 'other'}, '2026-11-05'),
    ({'identity_status': 'UNKNOWN'}, '2026-11-05'),
    ({'location': '서울특별시 동대문구 휘경동 372-1'}, '2026-11-05'),
    ({}, '2021-09-01'), ({}, None),
])
def test_other_lots_or_dates_do_not_fetch(changes, as_of):
    assert gazette.collect_site_height_reference(parcel(**changes), as_of, fetch=lambda: pytest.fail()) is None


def test_changed_document_and_provider_failure_keep_only_source():
    def unavailable():
        raise httpx.ConnectError('offline')

    for fetch in (lambda: b'changed', unavailable):
        item = gazette.collect_site_height_reference(parcel(), gazette.ISSUED, fetch=fetch)
        assert item['status'] == 'SOURCE_ONLY'
        assert item['numeric_candidates'] == []
        assert item['calculation_enabled'] is False
        assert item['source']['reference'].endswith('#page=69')


TABLE = '''건축시설계획 (변경)
평균 최고
6-1 동대문구 휘경동
기정 6-2
18층 27층
6-1 동대문구 휘경동 이하 이하
372번지 공동주택 (71m (91.5m
이하) 이하)
변경 6-2 25m'''


def test_changed_highest_column_and_lot_not_average_or_next_row():
    assert gazette._changed_row(TABLE) == (91.5, 27)


def test_document_example_requires_empty_sheet_and_never_sets_a_site_limit(monkeypatch):
    failure = {'pnu':gazette.PNU, 'code':'EUM_SHEET_EMPTY'}
    monkeypatch.setattr(gazette, '_page_text', lambda data: TABLE)
    def read(f, when=date(2026,11,8), use='공동주택'):
        return gazette.document_example(f, when, use, fetch=lambda: b'fixture')
    example = read(failure)
    assert example['scope']=='PUBLICATION_ONLY' and example['values']=={'height_limit_m':91.5,'storeys_limit':27}
    assert example['current_site_limit'] is None and not example['layout_calculation_enabled']
    assert not read({**failure,'code':'EUM_PARCEL_MISMATCH'}) and not read({**failure,'pnu':'other'})
    assert not read(failure,date(2020,1,1)) and not read(failure,use='업무시설')
    monkeypatch.setattr(gazette, '_page_text', lambda data: 'changed')
    assert 'values' not in read(failure)


@pytest.mark.parametrize('before,after', [
    ('평균 최고', '최고 평균'), ('372번지', '372-1번지'),
    ('공동주택', '학교'), ('변경 6-2', '기정 6-2'),
    ('18층 27층', '18층'), ('이하) 이하)', '이하) 이상)'),
])
def test_ambiguous_columns_or_other_lot_rejected(before, after):
    with pytest.raises(ValueError):
        gazette._changed_row(TABLE.replace(before, after))
