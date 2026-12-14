"""Receiving-side checks for nonlegacy dwelling types in shared-summary outputs."""
import copy
import csv
import io
from html.parser import HTMLParser

from app.export_formats import files


class Tables(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tables = []
        self.table = None
        self.row = None
        self.cell = None

    def handle_starttag(self, tag, attrs):
        if tag == 'table':
            self.table = []
        elif tag == 'tr' and self.table is not None:
            self.row = []
        elif tag in ('td', 'th') and self.row is not None:
            self.cell = ''

    def handle_data(self, data):
        if self.cell is not None:
            self.cell += data

    def handle_endtag(self, tag):
        if tag in ('td', 'th') and self.cell is not None:
            self.row.append(self.cell)
            self.cell = None
        elif tag == 'tr' and self.row is not None:
            self.table.append(self.row)
            self.row = None
        elif tag == 'table' and self.table is not None:
            self.tables.append(self.table)
            self.table = None


def test_46_55_summary_reaches_html_and_csv_without_legacy_keys_or_recalculation():
    floors = [
        {'building_id': 'A', 'floor_no': 1, 'kind': 'RESIDENTIAL', 'z_bottom_m': 0,
         'z_top_m': 3, 'outline_area_m2': 300, 'far_basis_m2': 275,
         'unit_counts': {'46': 2, '55': 3}},
        {'building_id': 'A', 'floor_no': 2, 'kind': 'RESIDENTIAL', 'z_bottom_m': 3,
         'z_top_m': 6, 'outline_area_m2': 320, 'far_basis_m2': 300,
         'unit_counts': {'46': 2, '55': 4}},
    ]
    summary = {
        'project': {'id': 'display-test', 'name': '46/55 조건부 시험',
                    'input_address': '시험 주소', 'data_class': 'SYNTHETIC_TEST'},
        'status': 'CONDITIONAL_TEST', 'scope': 'CURRENT', 'created_at': '2026-10-22T00:00:00Z',
        'rule_reference_date': None, 'sha256': 'a' * 64,
        'ground_ledger': {'total_units': 11, 'unit_counts': {'46': 4, '55': 7}, 'floors': floors},
        'parking_ledger': None, 'parking_details': None, 'geometry_objects': [],
        'scene': {'floors': []}, 'coordinate_reference': {'unit': 'm'},
        'unknown_reasons': ['실제 적합성 미검증'], 'rules': [], 'incentive_comparison': {},
        'selection': None, 'integration': None, 'reinspection': 'DISPLAY_ONLY', 'versions': {},
        'resume_archive_sha256': None, 'ifc_status': 'NOT_IMPLEMENTED_FUTURE_SCOPE',
    }
    before = copy.deepcopy(summary)
    content, _ = files(summary, {})
    parser = Tables()
    parser.feed(content['report.html'].decode())
    overview = dict(parser.tables[0][1:])
    assert overview['세대수'] == '11'
    assert overview['46형'] == '4' and overview['55형'] == '7'
    floor_table = parser.tables[1]
    rows = [dict(zip(floor_table[0], row)) for row in floor_table[1:]]
    assert [(row['46형'], row['55형']) for row in rows] == [('2', '3'), ('2', '4')]
    csv_rows = list(csv.DictReader(io.StringIO(content['floor-ledger.csv'].decode('utf-8-sig'))))
    assert [(row['units_46'], row['units_55']) for row in csv_rows] == [('2', '3'), ('2', '4')]
    assert all(row['units_59'] == row['units_84'] == '0' for row in csv_rows)
    assert summary == before
