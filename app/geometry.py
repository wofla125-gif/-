"""P02 horizontal geometry ledger. No regulatory or surveying approval is implied."""
import hashlib
import json
import math

from pyproj import CRS, Transformer, network
from pyproj.exceptions import ProjError
from shapely import affinity
from shapely.errors import GEOSException
from shapely.geometry import mapping, shape
from shapely.ops import transform, unary_union

from .models import BoundaryInput

network.set_network_enabled(False)
POLICY = {
    'version': 'geometry-policy-1', 'calculation_crs': 'EPSG:5186',
    'axis_order': 'xy', 'unit': 'm', 'roundtrip_m': 0.0001,
    'roundtrip_degree': 1e-8, 'area_numeric_abs_m2': 0.01,
    'area_numeric_relative': 1e-8, 'max_vertices': 20000,
    'rotation_positive': 'counterclockwise_from_grid_easting',
    'grid_north_axis': '+y', 'mirrored': False,
    'meaning': '수치 연산 검증 허용값이며 측량 정확도·법규 완화 기준이 아님',
}
CALC = CRS.from_epsg(5186)
WGS84 = CRS.from_epsg(4326)


class GeometryError(Exception):
    def __init__(self, code, message, status=422):
        self.code, self.message, self.status = code, message, status


def canonical_hash(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def fingerprint(project):
    return canonical_hash({'input_address': project['input_address'], 'selected_parcel_ids': sorted(project['site']['selected_parcel_ids'])})


def _geometry(value, budget):
    if set(value) != {'type', 'coordinates'} or value.get('type') not in {'Polygon', 'MultiPolygon'}:
        raise GeometryError('GEOMETRY_TYPE', '도형은 좌표 의미가 명시된 Polygon 또는 MultiPolygon이어야 합니다.')
    polygons = [value['coordinates']] if value['type'] == 'Polygon' else value['coordinates']
    if not isinstance(polygons, list) or not polygons:
        raise GeometryError('EMPTY_GEOMETRY', '빈 도형은 사용할 수 없습니다.')
    points = []
    for polygon in polygons:
        if not isinstance(polygon, list) or not polygon:
            raise GeometryError('INVALID_RING', '외곽선과 홀의 목록을 확인하세요.')
        for ring in polygon:
            if not isinstance(ring, list) or len(ring) < 4 or ring[0] != ring[-1]:
                raise GeometryError('OPEN_RING', '각 링은 점 4개 이상이며 시작점과 끝점이 같아야 합니다.')
            for i, point in enumerate(ring):
                if not isinstance(point, list) or len(point) != 2 or not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in point):
                    raise GeometryError('INVALID_COORDINATE', '좌표는 유한한 2차원 숫자여야 합니다. 높이는 별도 자료로 다룹니다.')
                if i and point == ring[i - 1]:
                    raise GeometryError('DUPLICATE_VERTEX', '연속 중복점은 원자료를 확인해 수정한 뒤 입력하세요.')
                points.append(point)
    budget[0] += len(points)
    if budget[0] > POLICY['max_vertices']:
        raise GeometryError('GEOMETRY_LIMIT', '도형 점 수가 기획 입력 한도를 초과했습니다.')
    result = shape(value)
    if result.is_empty or not result.is_valid or result.area <= 0:
        raise GeometryError('INVALID_GEOMETRY', '자기교차·홀·겹친 조각 등 도형 유효성을 확인하세요. 자동 보정하지 않습니다.')
    return result, points


def _inside_area(lon, lat, crs):
    area = crs.area_of_use
    return area is not None and area.west <= lon <= area.east and area.south <= lat <= area.north


def _transformer(source, target):
    return Transformer.from_crs(source, target, always_xy=True, allow_ballpark=False, only_best=True)


def _project(geometry, points, config):
    src = CRS.from_user_input(config.crs)
    if not all(math.isfinite(v) for v in config.origin):
        raise GeometryError('INVALID_FRAME', '로컬 원점은 유한한 좌표여야 합니다.')
    if config.format == 'GEOJSON_WGS84':
        if config.crs != 'EPSG:4326' or config.unit != 'degree' or config.origin != (0, 0) or config.rotation_deg != 0:
            raise GeometryError('COORDINATE_CONTRACT', '표준 GeoJSON은 WGS84 경위도이며 별도 투영·원점·회전을 지정할 수 없습니다.')
        if any(not (-180 <= x <= 180 and -90 <= y <= 90) for x, y in points):
            raise GeometryError('COORDINATE_RANGE', '경위도 범위를 벗어났습니다. 축 순서와 좌표 단위를 확인하세요.')
    elif not src.is_projected or config.unit != 'm' or any(a.unit_conversion_factor != 1 for a in src.axis_info[:2]):
        raise GeometryError('COORDINATE_CONTRACT', '사설 투영 도형은 검증된 미터 좌표계와 m 단위를 명시해야 합니다.')
    global_geometry = affinity.translate(affinity.rotate(geometry, config.rotation_deg, origin=(0, 0)), *config.origin)
    forward, to_lonlat = _transformer(src, CALC), _transformer(src, WGS84)
    geographic = transform(to_lonlat.transform, global_geometry)
    for polygon in ([geographic] if geographic.geom_type == 'Polygon' else geographic.geoms):
        for ring in [polygon.exterior, *polygon.interiors]:
            if any(not _inside_area(x, y, CALC) or (src.is_projected and not _inside_area(x, y, src)) for x, y in ring.coords):
                raise GeometryError('CRS_AREA_MISMATCH', '원본/계산 좌표계의 사용 지역과 도형이 맞지 않습니다. 축 순서·m/mm·원점을 확인하세요.')
    projected = transform(forward.transform, global_geometry)
    if projected.is_empty or not projected.is_valid or not math.isfinite(projected.area):
        raise GeometryError('TRANSFORM_FAILED', '좌표 변환 후 도형 유효성을 확인하지 못했습니다.')
    restored = transform(_transformer(CALC, src).transform, projected)
    restored = affinity.rotate(affinity.translate(restored, -config.origin[0], -config.origin[1]), -config.rotation_deg, origin=(0, 0))
    original_parts = [geometry] if geometry.geom_type == 'Polygon' else geometry.geoms
    restored_parts = [restored] if restored.geom_type == 'Polygon' else restored.geoms
    error = 0.0
    for before, after in zip(original_parts, restored_parts):
        for ring_a, ring_b in zip([before.exterior, *before.interiors], [after.exterior, *after.interiors]):
            error = max(error, max(math.dist(a, b) for a, b in zip(ring_a.coords, ring_b.coords)))
    tolerance = POLICY['roundtrip_degree'] if src.is_geographic else POLICY['roundtrip_m']
    if error > tolerance:
        raise GeometryError('ROUNDTRIP_FAILED', '좌표 왕복 오차가 수치 정책을 초과했습니다.')
    return projected, error, forward


def evaluate_boundary(data: BoundaryInput, project):
    if data.expected_revision != project['revision']:
        raise GeometryError('REVISION_CONFLICT', '프로젝트가 변경됐습니다. 다시 열어 경계를 검토하세요.', 409)
    selected = project['site']['selected_parcel_ids']
    pnus = [p.pnu for p in data.parcels]
    if not selected or len(set(pnus)) != len(pnus) or set(pnus) != set(selected):
        raise GeometryError('SELECTION_MISMATCH', '저장한 선택 필지마다 도형이 하나씩 필요합니다. 필지 선택을 먼저 저장하세요.')
    sources = {s.id: s for s in data.sources}
    if len(sources) != len(data.sources):
        raise GeometryError('DUPLICATE_SOURCE', '출처 ID가 중복됐습니다.')
    all_features = [*data.parcels, *data.exclusions, *data.roads, *data.surrounding]
    if len({f.id for f in all_features}) != len(all_features):
        raise GeometryError('DUPLICATE_FEATURE', '도형 ID는 전체 입력에서 고유해야 합니다.')
    if {f.source_id for f in all_features} != set(sources):
        raise GeometryError('SOURCE_MISMATCH', '각 도형의 출처와 실제로 사용한 출처 목록을 맞춰 주세요.')
    if any(s.data_class != project.get('data_class', 'REAL') for s in data.sources):
        raise GeometryError('DATA_CLASS_MISMATCH', '실제 프로젝트와 합성 시험 자료를 혼합할 수 없습니다.')
    for s in data.sources:
        provider = (s.provider + ' ' + s.reference).lower()
        if s.retention == 'USER_OWNED' and any(v in provider for v in ('vworld', '브이월드')):
            raise GeometryError('RETENTION_BLOCKED', '브이월드 출처는 사용자 소유 표시로 보관 정책을 바꿀 수 없습니다.')
        if s.retention == 'USER_OWNED' and len(s.rights_basis.strip()) < 8:
            raise GeometryError('RIGHTS_BASIS_REQUIRED', '직접 작성·소유한 도형의 보관 근거를 구체적으로 기록하세요.')
        if s.as_of is not None and s.as_of > s.acquired_on:
            raise GeometryError('SOURCE_DATE', '자료 기준일이 취득일보다 뒤입니다.')
    budget, projected, max_error, operations = [0], {}, 0.0, {}
    try:
        for item in all_features:
            geometry, points = _geometry(item.geometry, budget)
            result, error, operation = _project(geometry, points, data.coordinates)
            projected[item.id] = result
            max_error = max(max_error, error)
            operations[item.source_id] = {'description': operation.description, 'definition': operation.definition,
                'accuracy_m': operation.accuracy if operation.accuracy >= 0 else None,
                'accuracy_unknown_reason': None if operation.accuracy >= 0 else '변환 정확도 메타데이터 미제공'}
        parcel_shapes = [projected[p.id] for p in data.parcels]
        combined = unary_union(parcel_shapes)
        excluded = unary_union([projected[p.id] for p in [*data.exclusions, *data.roads]])
        boundary = combined.difference(excluded)
        if boundary.is_empty or boundary.area <= 0 or not boundary.is_valid or boundary.geom_type not in {'Polygon', 'MultiPolygon'}:
            raise GeometryError('EMPTY_BOUNDARY', '공제 후 유효한 사업경계가 남지 않았습니다.')
    except (ProjError, GEOSException, ValueError, TypeError, OverflowError):
        raise GeometryError('GEOMETRY_PROCESSING_ERROR', '좌표·도형 계약을 확인하세요. 계산할 수 없는 입력입니다.') from None
    original = data.model_dump(mode='json', exclude={'expected_revision'})
    raw_sum = sum(p.area for p in parcel_shapes)
    duplicate_area = max(0.0, raw_sum - combined.area)
    official_complete = all(p.official_area_m2 is not None and p.official_area_reference for p in data.parcels)
    if any(p.official_area_m2 is not None and not p.official_area_reference for p in data.parcels):
        raise GeometryError('OFFICIAL_AREA_SOURCE', '장부 면적에는 별도 장부 출처가 필요합니다.')
    official_total = sum(p.official_area_m2 for p in data.parcels) if official_complete else None
    warnings = []
    if duplicate_area > POLICY['area_numeric_abs_m2']:
        warnings.append('필지 도형에 중복·겹침이 있습니다. 합집합 면적은 중복을 제거하지만 원자료 대조가 필요합니다.')
    outside = excluded.difference(combined).area
    if outside > POLICY['area_numeric_abs_m2']:
        warnings.append('도로·제외 영역의 일부가 선택 필지 밖에 있습니다. 실제 공제량은 교차 영역으로 계산했습니다.')
    if official_total is not None and abs(official_total - raw_sum) > POLICY['area_numeric_abs_m2'] + raw_sum * POLICY['area_numeric_relative']:
        warnings.append('장부 면적과 GIS 필지 합계가 다릅니다. 수치 정책은 측량 오차의 허용 판정이 아닙니다.')
    if boundary.geom_type == 'MultiPolygon':
        warnings.append('사업경계가 여러 조각입니다. 모든 조각을 보존했으며 연결성을 가정하지 않습니다.')
    if not data.project_scope_confirmed:
        warnings.append('사업 포함 범위가 사용자에 의해 확인되지 않았습니다.')
    if data.roads_status == 'UNKNOWN' or data.exclusions_status == 'UNKNOWN':
        warnings.append('도로·제외 영역의 검토가 완료되지 않아 경계 면적은 조건부입니다.')
    origin = [boundary.bounds[0], boundary.bounds[1]]
    local = affinity.translate(boundary, -origin[0], -origin[1])
    can_persist = all(s.retention == 'USER_OWNED' for s in data.sources)
    return {
        'schema_version': '1.0', 'object_type': 'SiteBoundaryVersion',
        'input_fingerprint': fingerprint(project), 'geometry_policy': dict(POLICY),
        'input_sha256': canonical_hash(original), 'original_input': original,
        'calculation': {'format': 'PROJECTED_GEOMETRY_V1', 'crs': CALC.to_string(), 'unit': 'm', 'axis_order': 'xy', 'origin': [0, 0], 'rotation_deg': 0, 'geometry': mapping(boundary)},
        'local': {'format': 'PROJECTED_GEOMETRY_V1', 'crs': CALC.to_string(), 'unit': 'm', 'axis_order': 'xy', 'origin': origin, 'rotation_deg': 0, 'geometry': mapping(local)},
        'display_geojson': mapping(transform(_transformer(CALC, WGS84).transform, boundary)),
        'areas': {'official_parcel_total_m2': official_total, 'gis_parcel_sum_m2': raw_sum,
                  'gis_union_m2': combined.area, 'duplicate_counted_area_m2': duplicate_area,
                  'known_exclusion_intersection_m2': combined.intersection(excluded).area,
                  'excluded_within_parcels_m2': combined.intersection(excluded).area if data.roads_status == 'REVIEWED' and data.exclusions_status == 'REVIEWED' else None,
                  'exclusion_outside_parcels_m2': outside, 'boundary_m2': boundary.area,
                  'surrounding_m2': sum(projected[p.id].area for p in data.surrounding) if data.surrounding_status == 'REVIEWED' else None,
                  'regulatory_site_area_m2': None},
        'parcel_areas': [{'pnu': p.pnu, 'gis_area_m2': projected[p.id].area, 'official_area_m2': p.official_area_m2, 'official_area_reference': p.official_area_reference} for p in data.parcels],
        'unknown_reasons': {'official_parcel_total_m2': None if official_complete else '전체 필지의 장부 면적·장부 출처가 확보되지 않음',
                           'excluded_within_parcels_m2': None if data.roads_status == 'REVIEWED' and data.exclusions_status == 'REVIEWED' else '도로·제외 영역 전체의 검토가 완료되지 않음',
                           'regulatory_site_area_m2': '법규·사업방식에 따른 산정 절차를 P03에서 확정해야 함',
                           'vertical_datum': '표고·기준고 미확인', 'surrounding_completeness': '주변 도로·건물·지형의 완전성 미확인'},
        'coordinate_check': {'roundtrip_error': max_error, 'source_unit': data.coordinates.unit,
                             'source_crs_wkt': CRS.from_user_input(data.coordinates.crs).to_wkt(),
                             'calculation_crs_wkt': CALC.to_wkt(),
                             'always_xy': True, 'operations': operations, 'area_of_use': {'name': CALC.area_of_use.name, 'bounds': CALC.area_of_use.bounds}},
        'status': ('GEOMETRY_REVIEWED' if data.roads_status == 'REVIEWED' and data.exclusions_status == 'REVIEWED' else 'CONDITIONAL_GEOMETRY') if data.project_scope_confirmed else 'SCOPE_UNCONFIRMED',
        'scope_status': 'CONFIRMED' if data.project_scope_confirmed else 'UNCONFIRMED',
        'completeness': {'roads': data.roads_status, 'exclusions': data.exclusions_status, 'surrounding': data.surrounding_status},
        'warnings': warnings, 'retention': {'can_persist': can_persist, 'mode': 'USER_OWNED' if can_persist else 'TRANSIENT_ONLY',
            'reason': '직접 작성·소유한 자료의 근거를 기록한 입력' if can_persist else '제공기관 보관 허가 미확인 또는 일시 사용 자료 포함'},
        'actual_site_verified': False, 'regulatory_status': 'UNKNOWN',
    }
