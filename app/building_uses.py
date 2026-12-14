"""Statutory main-use labels, not an occupancy or site-eligibility decision."""
import json
from pathlib import Path

CATALOG = json.loads((Path(__file__).parent / 'static/building-uses.json').read_text(encoding='utf-8'))
NAMES = frozenset(row['name'] for row in CATALOG['items'])


DEFAULT_USE = '공동주택'


def effective_use(value):
    return value or DEFAULT_USE


def validate_use(value):
    if value is not None and value not in NAMES:
        from .geometry import GeometryError
        raise GeometryError('BUILDING_USE', '건축법 시행령 별표 1의 건축물 용도를 목록에서 선택하세요.')
