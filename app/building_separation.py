"""Pure facade-aware separation geometry; research policies are not legal approval.

``prepare_building`` accepts an id, a raw P04 ``template`` and a ``placement``
(x_m/y_m, CCW rotation_deg, base_elevation_m). It transforms used floor outlines
and full collinear boundary walls once. ``evaluate_prepared_pair`` can reuse that
result while trying placements. No DB, provider, LLM or global geometry cache is
used. All results are ordinary JSON-compatible dictionaries.

PRIMARY_DAYLIGHT marks the *whole containing wall*, never just a window segment.
OPAQUE does not mean SIDE. Optional building ``wall_metadata`` uses a facade id,
``plan_id:facade_id`` or the reported ``plan_id:p0:r0:w0`` wall id. It may contain
``role='SIDE'``, ``classification_verified=True`` and
``daylight_window_area_ge_0_5_m2=True/False``. Missing classifications, height
references, scope and exceptions cannot produce a legal PASS. A model FAIL is
an explicit conditional-policy violation, not a statutory conclusion.

Daylight separation uses both opposed building-part heights, including an
opaque target (MOLEG 21-0403). Each target used-floor outline retains its own
top and normal distance; a set-back upper part never lends its greater height
to the nearer lower part's distance.

General-a openings include small windows (MOLEG 21-0590). The separate 0.5m2
predicate does not erase opening presence or authorize a SIDE wall. A possible
small-window/true-side-wall d exception remains unreviewed; the reported model
uses the conditional general-a rule and never certifies that exception.
"""
from dataclasses import dataclass, field, replace
import math
from typing import Any, Mapping, Sequence

from shapely import affinity
from shapely.errors import GEOSException
from shapely.geometry import LineString, Point, Polygon, box, mapping, shape
from shapely.geometry.polygon import orient
from shapely.ops import nearest_points, unary_union

VERSION = 'facade-separation-2'
EXCEPTIONS = ('LOWER_BUILDING_B', 'FACILITIES_C', 'CONTINUOUS_SUNLIGHT_ALTERNATIVE')


@dataclass(frozen=True)
class SeparationPolicy:
    """Ratios/distances must be supplied by the caller's dated policy contract.

    No national/municipal ratio is silently chosen here. Legal scope additionally
    requires a source/date and reviewed NOT_APPLICABLE exception decisions. An
    APPLIES exception needs its own implementation; it cannot approve this model.
    legal_scope_verified is the caller's full applicability assertion, including
    use, intervening roads, district plans, hierarchy, time and parcel scope;
    this pure geometry module does not verify any of those external facts.
    ``numeric_tolerance_m`` is floating point tolerance, not a legal relaxation.
    """
    daylight_height_ratio: float | None = None
    profile: str = 'UNVERIFIED'
    no_daylight_to_side_m: float | None = None
    side_to_side_m: float | None = None
    legal_scope_verified: bool = False
    source_reference: str | None = None
    as_of: str | None = None
    relative_ground_verified: bool = False
    exception_applicability: Mapping[str, str] = field(default_factory=dict)
    numeric_tolerance_m: float = 1e-7

    def __post_init__(self):
        for name in ('daylight_height_ratio', 'no_daylight_to_side_m', 'side_to_side_m'):
            value = getattr(self, name)
            if value is not None and (not _number(value) or value < 0):
                raise ValueError(name+' must be a finite nonnegative number or None')
        if not _number(self.numeric_tolerance_m) or not 0 < self.numeric_tolerance_m <= .001:
            raise ValueError('numeric_tolerance_m must be in (0, .001]')
        if any(value not in ('UNKNOWN', 'NOT_APPLICABLE', 'APPLIES')
               for value in self.exception_applicability.values()):
            raise ValueError('Exception applicability must be explicit')


@dataclass(frozen=True)
class PreparedWall:
    id: str
    plan_id: str
    floor_nos: tuple[int, ...]
    line: Any
    normal: tuple[float, float]
    top_m: float
    kind: str
    role: str | None
    classification_verified: bool
    opening_ids: tuple[str, ...]
    reasons: tuple[str, ...] = ()
    opening_presence: str = 'UNKNOWN'
    daylight_window_area_ge_0_5_m2: bool | None = None


@dataclass(frozen=True)
class PreparedFootprint:
    geometry: Any
    floor_nos: tuple[int, ...]
    top_m: float | None = None
    plan_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class PreparedBuilding:
    id: str
    walls: tuple[PreparedWall, ...]
    footprints: tuple[PreparedFootprint, ...]
    footprint: Any
    base_elevation_m: float
    height_reference_elevation_m: float
    height_reference_verified: bool
    issues: tuple[str, ...] = ()


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _plain(value):
    return value.model_dump(mode='json') if hasattr(value, 'model_dump') else value


def _policy(value):
    return value if isinstance(value, SeparationPolicy) else SeparationPolicy(**dict(value))


def _points(geometry):
    if geometry.is_empty:
        return []
    if geometry.geom_type == 'Polygon':
        return list(geometry.exterior.coords) + [p for ring in geometry.interiors for p in ring.coords]
    if hasattr(geometry, 'geoms'):
        return [p for part in geometry.geoms for p in _points(part)]
    return list(geometry.coords)


def _full_edges(coords, tolerance):
    """Merge adjacent collinear ring vertices, including the ring's closing seam."""
    points = [tuple(p[:2]) for p in coords[:-1]]
    changed = True
    while changed and len(points) > 3:
        changed = False
        for index in range(len(points)):
            a, b, c = points[index-1], points[index], points[(index+1) % len(points)]
            u, v = (b[0]-a[0], b[1]-a[1]), (c[0]-b[0], c[1]-b[1])
            if (abs(u[0]*v[1]-u[1]*v[0]) <= tolerance*max(math.hypot(*u), math.hypot(*v))
                    and u[0]*v[0]+u[1]*v[1] >= 0):
                points.pop(index)
                changed = True
                break
    return [(a, points[(index+1) % len(points)]) for index, a in enumerate(points)]


def _overlap_interval(wall, segment, tolerance):
    """Interval of a collinear facade on its full wall; no buffering across corners."""
    a, b = list(wall.coords)
    length = wall.length
    if length <= tolerance:
        return None
    tx, ty = (b[0]-a[0])/length, (b[1]-a[1])/length
    values = []
    for x, y in segment.coords:
        dx, dy = x-a[0], y-a[1]
        if abs(dx*ty-dy*tx) > tolerance:
            return None
        values.append(dx*tx+dy*ty)
    lo, hi = max(0., min(values)), min(length, max(values))
    return (lo, hi) if hi-lo > tolerance else None


def _covered(intervals, length, tolerance):
    end = 0.
    for lo, hi in sorted(intervals):
        if lo > end+tolerance:
            return False
        end = max(end, hi)
    return end >= length-tolerance


def _wall_classification(line, faces, metadata, plan_id, wall_id, tolerance):
    matched, intervals = [], []
    whole = metadata.get(wall_id, {})
    for face in faces:
        try:
            interval = _overlap_interval(line, LineString(face['points']), tolerance)
        except (KeyError, TypeError, ValueError):
            continue
        if interval is None:
            continue
        info = {**face, **metadata.get(face.get('id'), {}),
                **metadata.get(plan_id+':'+str(face.get('id')), {}), **whole}
        matched.append(info)
        intervals.append(interval)
    complete = _covered(intervals, line.length, tolerance)
    reasons, openings = [], []
    daylight, unknown_opening, area_values = False, False, []
    for face in matched:
        declared = face.get('daylight_window_area_ge_0_5_m2')
        # Presence for general a and the >=0.5m2 predicate for a possible d
        # exception are distinct. A small opening cannot become an opaque side.
        if face.get('kind') in ('PRIMARY_DAYLIGHT','OTHER_WINDOW') or declared is True:
            daylight = True
            openings.append(str(face.get('id', 'unknown-opening')))
            area_values.append(declared)
            if face.get('kind') == 'OTHER_WINDOW':
                reasons.append('OTHER_WINDOW_CONDITIONAL_GENERAL_A')
        elif face.get('kind') not in ('OPAQUE', 'OTHER_WINDOW', 'PRIMARY_DAYLIGHT'):
            unknown_opening = True
    if whole.get('daylight_window_area_ge_0_5_m2') is True:
        daylight = True
    kind = 'DAYLIGHT' if daylight else 'UNKNOWN' if unknown_opening or not complete else 'NO_DAYLIGHT'
    presence='PRESENT' if daylight else 'ABSENT' if kind=='NO_DAYLIGHT' else 'UNKNOWN'
    threshold=(True if whole.get('daylight_window_area_ge_0_5_m2') is True or True in area_values
               else False if whole.get('daylight_window_area_ge_0_5_m2') is False
               or presence=='ABSENT' or area_values and all(v is False for v in area_values) else None)
    if presence=='PRESENT' and threshold is False:
        reasons.append('SMALL_OPENING_TO_SIDE_D_UNREVIEWED_GENERAL_A_MODEL')
    if kind == 'UNKNOWN':
        reasons.append('DAYLIGHT_WINDOW_CLASSIFICATION_UNVERIFIED')
    # A facade is a window/wall segment, not an architectural side-wall label.
    roles = {face.get('role') for face in matched}
    role = whole.get('role') or ('SIDE' if complete and roles == {'SIDE'} else None)
    if role not in (None, 'SIDE', 'OTHER', 'MAIN'):
        reasons.append('UNSUPPORTED_WALL_ROLE')
        role = None
    if role=='SIDE' and presence!='ABSENT':
        reasons.append('OPENING_PRESENT_SIDE_ROLE_CONFLICT' if presence=='PRESENT'
                       else 'SIDE_OPENING_ABSENCE_UNVERIFIED')
        role=None
    relevant = [f for f in matched if str(f.get('id')) in openings] if daylight else matched
    verified = whole.get('classification_verified') is True or (
        bool(relevant) and all(f.get('classification_verified') is True for f in relevant)
        and (daylight or complete))
    if not verified:
        reasons.append('WALL_CLASSIFICATION_NOT_VERIFIED')
    return kind, role, verified, tuple(openings), tuple(sorted(set(reasons))), presence, threshold


def _normal_clip(wall, target, tolerance, min_distance=0.):
    """Exact normal projection of an entire wall onto a target polygon.

    In wall coordinates s is tangential and d is outward. Intersecting the
    polygon with 0<=s<=wall.length,d>=0 gives the exact minimum, including
    diagonal faces, partial overlap and holes. This is not a point/ray sample.
    """
    a, b = list(wall.line.coords)
    length = wall.line.length
    tx, ty = (b[0]-a[0])/length, (b[1]-a[1])/length
    nx, ny = wall.normal
    local = affinity.affine_transform(target, [tx, ty, nx, ny,
                                              -a[0]*tx-a[1]*ty, -a[0]*nx-a[1]*ny])
    if local.is_empty or local.bounds[3] < min_distance-tolerance:
        return None
    clipped = local.intersection(box(0., min_distance, length,
                                     max(min_distance+1., local.bounds[3]+1.)))
    if clipped.is_empty:
        return None
    s, distance = min(_points(clipped), key=lambda p: (p[1], p[0]))[:2]
    source = [a[0]+s*tx, a[1]+s*ty]
    target_point = [source[0]+distance*nx, source[1]+distance*ny]
    return {'distance': max(0., float(distance)), 'source': source, 'target': target_point,
            'normal': [nx, ny], 'tangent_coordinate_m': float(s),
            'boundary_only': clipped.bounds[2]-clipped.bounds[0] <= tolerance,
            'positive_area': clipped.area > tolerance*tolerance}


def _parallel_facing_span(wall, other, tolerance):
    """Only unambiguous parallel d/e cases; nearest corners do not prove facing.

    Angled side-wall applicability is deliberately unresolved, while general
    daylight geometry supports arbitrary rotations and diagonal target faces.
    """
    if sum(a*b for a, b in zip(wall.normal, other.normal)) > -1.+1e-8:
        return False
    a, b = list(wall.line.coords)
    tx, ty = (b[0]-a[0])/wall.line.length, (b[1]-a[1])/wall.line.length
    values = [(x-a[0])*tx+(y-a[1])*ty for x, y in other.line.coords]
    if min(wall.line.length, max(values))-max(0., min(values)) <= tolerance:
        return False
    point = list(other.line.coords)[0]
    return (point[0]-a[0])*wall.normal[0]+(point[1]-a[1])*wall.normal[1] > tolerance


def prepare_building(building, *, numeric_tolerance_m=1e-7):
    """Prepare one raw P04 building; incomplete inputs return issues, never PASS.

    ``height_reference_elevation_m`` is an absolute world elevation. Without it,
    the model uses base_elevation_m and explicitly leaves legal heights unknown.
    A verified height reference also requires ``height_reference_verified=True``.
    """
    if isinstance(building, PreparedBuilding):
        return building
    raw = _plain(building)
    ident = str(raw.get('id', 'UNKNOWN'))
    issues, walls, footprints, plan_footprints = [], [], [], {}
    base, height_reference, reference_verified = 0., 0., False
    try:
        packet = _plain(raw.get('template', raw.get('raw_input', {})))
        if packet.get('unit', 'm') != 'm' or packet.get('axis_order', 'xy') != 'xy':
            raise ValueError('expected local metre xy input')
        placement = _plain(raw.get('placement', {}))
        x, y = placement.get('x_m', 0.), placement.get('y_m', 0.)
        angle, base = placement.get('rotation_deg', 0.), placement.get('base_elevation_m', 0.)
        reference = packet.get('reference_point', [0., 0.])
        if not all(_number(v) for v in (x, y, angle, base, *reference)) or len(reference) != 2:
            raise ValueError('invalid rigid transform')
        height_reference = raw.get('height_reference_elevation_m', base)
        if not _number(height_reference):
            raise ValueError('invalid height reference')
        reference_verified = raw.get('height_reference_verified') is True and 'height_reference_elevation_m' in raw
        if not reference_verified:
            issues.append('HEIGHT_REFERENCE_UNVERIFIED')
        metadata = raw.get('wall_metadata', {})
        if not isinstance(metadata, Mapping):
            raise ValueError('invalid wall metadata')

        def transform(geometry):
            return affinity.translate(affinity.rotate(geometry, angle, origin=tuple(reference)),
                                      x-reference[0], y-reference[1])

        plans = {p['id']: p for p in packet.get('plans', [])}
        used = {}
        for floor in packet.get('floors', []):
            plan_id = floor.get('plan_id')
            bottom, height = floor.get('elevation_m'), floor.get('height_m')
            if plan_id not in plans or not _number(bottom) or not _number(height) or height <= 0:
                issues.append('FLOOR_GEOMETRY_OR_HEIGHT_UNRESOLVED')
                continue
            info = used.setdefault(plan_id, {'floors': [], 'top': base+bottom+height})
            info['floors'].append(floor.get('floor_no'))
            info['top'] = max(info['top'], base+bottom+height)
        if not used:
            issues.append('NO_USED_FLOOR_GEOMETRY')
        for plan_id, info in used.items():
            plan = plans[plan_id]
            local = shape(plan['outline'])
            if local.is_empty or not local.is_valid or local.geom_type not in ('Polygon', 'MultiPolygon'):
                issues.append('INVALID_USED_FLOOR_GEOMETRY')
                continue
            if any(not _number(v) for p in _points(local) for v in p):
                issues.append('INVALID_USED_FLOOR_GEOMETRY')
                continue
            world = transform(local)
            plan_footprints[plan_id] = world
            floors = tuple(sorted(set(info['floors'])))
            footprints.append(PreparedFootprint(world, floors, info['top'], (plan_id,)))
            components = list(local.geoms) if local.geom_type == 'MultiPolygon' else [local]
            for part_index, component in enumerate(components):
                poly = orient(component, sign=1.)
                if poly.interiors:
                    issues.append('SAME_BUILDING_COURTYARD_SCOPE_UNRESOLVED')
                for ring_index, ring in enumerate([poly.exterior, *poly.interiors]):
                    for wall_index, (a, b) in enumerate(_full_edges(list(ring.coords), numeric_tolerance_m)):
                        local_line = LineString([a, b])
                        if local_line.length <= numeric_tolerance_m:
                            continue
                        wall_id = f'{plan_id}:p{part_index}:r{ring_index}:w{wall_index}'
                        kind, role, verified, openings, reasons, presence, threshold = _wall_classification(
                            local_line, plan.get('facades', []), metadata, plan_id, wall_id, numeric_tolerance_m)
                        line = transform(local_line)
                        wa, wb = list(line.coords)
                        normal = ((wb[1]-wa[1])/line.length, -(wb[0]-wa[0])/line.length)
                        walls.append(PreparedWall(wall_id, plan_id, floors, line, normal,
                                                  info['top'], kind, role, verified, openings, reasons,
                                                  presence, threshold))
    except (KeyError, TypeError, ValueError, AttributeError, IndexError, GEOSException):
        issues.append('INVALID_BUILDING_INPUT')
    footprint = unary_union([p.geometry for p in footprints]) if footprints else Polygon()
    # A window on a lower section also classifies collinear overlapping upper
    # sections. Their own top height remains local, preserving stepped profiles.
    promoted = []
    for wall in walls:
        related = [other for other in walls if other.kind == 'DAYLIGHT'
                   and sum(a*b for a, b in zip(wall.normal, other.normal)) > 1.-1e-8
                   and _overlap_interval(wall.line, other.line, numeric_tolerance_m) is not None]
        if related and wall.kind != 'DAYLIGHT':
            verified = all(w.classification_verified for w in related)
            related_reasons = {r for other in related for r in other.reasons}
            local_reasons = {r for r in wall.reasons if r not in
                             ('DAYLIGHT_WINDOW_CLASSIFICATION_UNVERIFIED', 'WALL_CLASSIFICATION_NOT_VERIFIED')}
            if wall.role=='SIDE':
                local_reasons.add('OPENING_PRESENT_SIDE_ROLE_CONFLICT')
            thresholds=[other.daylight_window_area_ge_0_5_m2 for other in related]
            wall = replace(wall, kind='DAYLIGHT', opening_ids=tuple(sorted({o for w in related for o in w.opening_ids})),
                           classification_verified=verified, reasons=tuple(sorted(local_reasons | related_reasons)),
                           role=None if wall.role=='SIDE' else wall.role,opening_presence='PRESENT',
                           daylight_window_area_ge_0_5_m2=(True if True in thresholds else
                               False if all(v is False for v in thresholds) else None))
        promoted.append(wall)
    # Identical repeated plan outlines need a single target projection. Stacked
    # copies of the same wall need only their greatest top, with all floors cited.
    footprint_map = {}
    for entry in footprints:
        key = entry.geometry.wkb
        old = footprint_map.get(key)
        footprint_map[key] = PreparedFootprint(
            entry.geometry, tuple(sorted(set(entry.floor_nos+(old.floor_nos if old else ())))),
            max(entry.top_m, old.top_m) if old else entry.top_m,
            tuple(sorted(set(entry.plan_ids+(old.plan_ids if old else ())))))
    wall_map = {}
    for wall in promoted:
        key = (wall.line.wkb, wall.kind, wall.role, wall.classification_verified)
        old = wall_map.get(key)
        wall_map[key] = replace(wall, top_m=max(wall.top_m, old.top_m) if old else wall.top_m,
                                floor_nos=tuple(sorted(set(wall.floor_nos+(old.floor_nos if old else ())))))
    walls = tuple(wall_map.values())
    if not footprint.is_empty:
        for wall in walls:
            # Different z sections of an ordinary stepback are not opposed
            # same-floor walls. Test the source's complete used floor plan,
            # which still includes holes and disconnected same-floor parts.
            self_hit = _normal_clip(wall, plan_footprints[wall.plan_id], numeric_tolerance_m,
                                    min_distance=numeric_tolerance_m*10)
            if self_hit and self_hit['positive_area']:
                issues.append('SAME_BUILDING_SELF_FACING_SCOPE_UNRESOLVED')
                break
    return PreparedBuilding(ident, walls, tuple(footprint_map.values()), footprint,
                            float(base) if _number(base) else 0.,
                            float(height_reference) if _number(height_reference) else 0.,
                            reference_verified, tuple(sorted(set(issues))))


def _scope_reasons(first, second, policy):
    reasons = list(first.issues+second.issues)
    if not policy.legal_scope_verified or not policy.source_reference or not policy.as_of:
        reasons.append('POLICY_LEGAL_SCOPE_UNVERIFIED')
    if (abs(first.base_elevation_m-second.base_elevation_m) > policy.numeric_tolerance_m
            and not policy.relative_ground_verified):
        reasons.append('RELATIVE_GROUND_RULE_UNRESOLVED')
    for key in EXCEPTIONS:
        applicability = policy.exception_applicability.get(key, 'UNKNOWN')
        if applicability != 'NOT_APPLICABLE':
            reasons.append(key+('_UNIMPLEMENTED' if applicability == 'APPLIES' else '_UNREVIEWED'))
    return sorted(set(reasons))


def _aggregate(checks):
    statuses = [c['model_status'] for c in checks]
    if 'FAIL' in statuses:
        return 'FAIL'
    if 'UNKNOWN' in statuses or not statuses:
        return 'UNKNOWN'
    return 'PASS' if 'PASS' in statuses else 'NOT_APPLICABLE'


def _record(first, second, wall, rule, hit, required, reasons, policy, target_floors=(),
            target_wall=None, measurement='PERPENDICULAR_TO_FULL_WALL',
            target_height=None, height_basis=None, target_plan_ids=()):
    measured = hit['distance'] if hit else None
    if hit is None:
        status = 'NOT_APPLICABLE'
        reason = 'Target used-floor footprint is outside this wall outward normal projection.'
    elif hit.get('boundary_only'):
        status = 'UNKNOWN'
        reason = 'Only an endpoint of the wall normal strip meets the target; facing scope needs review.'
        reasons = list(reasons)+['NORMAL_PROJECTION_CORNER_TANGENCY_UNRESOLVED']
    elif required is None:
        status = 'UNKNOWN'
        reason = 'A required ratio, height, wall role or window classification is unresolved.'
    else:
        status = 'FAIL' if measured+policy.numeric_tolerance_m < required else 'PASS'
        reason = 'Conditional model distance '+('is below' if status == 'FAIL' else 'meets')+' the supplied policy requirement.'
    legal = status if not reasons else 'UNKNOWN'
    if status == 'NOT_APPLICABLE':
        legal = 'NOT_APPLICABLE'
    result = {'source_building_id': first.id, 'target_building_id': second.id,
              'source_wall_id': wall.id if wall else None,
              'target_wall_id': target_wall.id if target_wall else None,
              'source_floor_nos': list(wall.floor_nos) if wall else [],
              'target_floor_nos': list(target_floors), 'rule': rule,
              'measurement': measurement, 'measured_distance_m': measured,
              'required_distance_m': required,
              'source_height_m': wall.top_m-first.height_reference_elevation_m if wall else None,
              'target_height_m': target_height if target_height is not None else
                  target_wall.top_m-second.height_reference_elevation_m if target_wall else None,
              'height_basis': height_basis,
              'height_interpretation': 'MOLEG_21_0403' if height_basis else None,
              'target_plan_ids': list(target_plan_ids),
              'status': status, 'model_status': status, 'legal_status': legal,
              'reason': reason, 'unresolved_reasons': sorted(set(reasons)),
              'source_opening_ids': list(wall.opening_ids) if wall else [],
              'source_opening_presence': wall.opening_presence if wall else None,
              'source_daylight_window_area_ge_0_5_m2': wall.daylight_window_area_ge_0_5_m2 if wall else None,
              'opening_interpretation': 'MOLEG_21_0590_CONDITIONAL_GENERAL_A' if rule=='DAYLIGHT_PERPENDICULAR_HEIGHT' else None,
              'wall_geometry': mapping(wall.line) if wall else None,
              'geometry_witness': {'type': 'LineString', 'coordinates': [hit['source'], hit['target']]} if hit else None}
    return result


def evaluate_prepared_pair(first, second, policy, *, include_checks=True, stop_on_failure=False):
    """Evaluate one unordered pair, including both directed daylight-wall checks.

    With stop_on_failure, geometry work stops at the first explicit model FAIL;
    ``complete=False`` records the deliberately incomplete diagnostic list.
    include_checks=False reduces result size without changing its disposition.
    """
    policy = _policy(policy)
    first, second = prepare_building(first), prepare_building(second)
    reasons = _scope_reasons(first, second, policy)
    checks, complete = [], True

    def finish():
        status = _aggregate(checks)
        legal = 'UNKNOWN' if reasons or any(c['legal_status'] == 'UNKNOWN' for c in checks) else status
        return {'building_ids': [first.id, second.id], 'status': status, 'model_status': status,
                'legal_status': legal, 'complete': complete, 'policy_profile': policy.profile,
                'unresolved_reasons': sorted(set(reasons+[r for c in checks for r in c['unresolved_reasons']])),
                'unresolved_exceptions': [r for r in reasons if any(r.startswith(k) for k in EXCEPTIONS)],
                'checks': checks if include_checks else [], 'check_count': len(checks)}

    if first.id == second.id:
        reasons.append('SAME_BUILDING_PAIR_UNSUPPORTED')
        return finish()
    if first.footprint.is_empty or second.footprint.is_empty:
        reasons.append('MISSING_USED_FLOOR_GEOMETRY')
        return finish()
    # Touching/overlapping plan footprints cannot silently pass a spacing model.
    if first.footprint.intersects(second.footprint):
        a, b = nearest_points(first.footprint, second.footprint)
        hit = {'distance': 0., 'source': list(a.coords[0]), 'target': list(b.coords[0])}
        record = _record(first, second, None, 'GEOMETRIC_COLLISION', hit, 0., reasons, policy,
                         measurement='USED_FLOOR_FOOTPRINT_INTERSECTION')
        record.update(status='FAIL', model_status='FAIL', legal_status='UNKNOWN',
                      reason='Used floor outlines touch or overlap; separation is not established.')
        checks.append(record)
        if stop_on_failure:
            complete = False
            return finish()
    for source, target in ((first, second), (second, first)):
        for wall in source.walls:
            wall_reasons = list(reasons+list(wall.reasons))
            height = wall.top_m-source.height_reference_elevation_m
            for footprint in target.footprints:
                hit = _normal_clip(wall, footprint.geometry, policy.numeric_tolerance_m)
                if wall.kind == 'DAYLIGHT':
                    target_height=(footprint.top_m-target.height_reference_elevation_m
                                   if footprint.top_m is not None else None)
                    required=(max(height,target_height)*policy.daylight_height_ratio
                              if height>0 and target_height is not None and target_height>0
                              and policy.daylight_height_ratio is not None else None)
                    if required is None:
                        wall_reasons.append('DAYLIGHT_RATIO_OR_HEIGHT_UNRESOLVED')
                    record = _record(source, target, wall, 'DAYLIGHT_PERPENDICULAR_HEIGHT',
                                     hit, required, wall_reasons, policy, footprint.floor_nos,
                                     target_height=target_height,
                                     height_basis='MAX_SOURCE_WALL_AND_TARGET_FLOOR_PART',
                                     target_plan_ids=footprint.plan_ids)
                else:
                    # Side-wall rules need the *full opposing wall* roles. An
                    # OPAQUE P04 segment alone is never enough to infer them.
                    # Explicit side rules below resolve a normal hit only if
                    # its first-hit boundary actually has a known side role.
                    known_side_hit = (hit is not None and wall.kind == 'NO_DAYLIGHT'
                                      and not hit.get('boundary_only')
                                      and any(other.role == 'SIDE' and other.kind == 'NO_DAYLIGHT'
                                              and other.line.distance(Point(hit['target'])) <= policy.numeric_tolerance_m
                                              and _parallel_facing_span(wall, other, policy.numeric_tolerance_m)
                                              for other in target.walls))
                    if known_side_hit:
                        continue
                    record = _record(source, target, wall, 'WALL_CLASSIFICATION_UNRESOLVED',
                                     hit, None, wall_reasons+['SIDE_WALL_ROLE_OR_OPPOSING_CLASSIFICATION_UNRESOLVED'],
                                     policy, footprint.floor_nos)
                checks.append(record)
                if stop_on_failure and record['model_status'] == 'FAIL':
                    complete = False
                    return finish()
        # Explicit d/e cases use complete wall segments rather than outlines,
        # windows or a building-centroid/global-radius approximation.
        for wall in source.walls:
            if wall.kind != 'NO_DAYLIGHT':
                continue
            for other in target.walls:
                if other.role != 'SIDE' or other.kind != 'NO_DAYLIGHT':
                    continue
                if not _parallel_facing_span(wall, other, policy.numeric_tolerance_m):
                    continue
                a, b = nearest_points(wall.line, other.line)
                rule = 'SIDE_TO_SIDE' if wall.role == 'SIDE' else 'NO_DAYLIGHT_TO_SIDE'
                required = policy.side_to_side_m if wall.role == 'SIDE' else policy.no_daylight_to_side_m
                local_reasons = reasons+list(wall.reasons)+list(other.reasons)
                # In a courtyard/self-facing building, an opposed side wall
                # may be behind another part. Until exposed facing spans are
                # resolved, d/e cannot create a hard model rejection. General
                # daylight checks remain independently reported above.
                if any('SAME_BUILDING_' in reason for reason in reasons):
                    required = None
                    local_reasons.append('SIDE_WALL_EXPOSURE_SCOPE_UNRESOLVED')
                if required is None:
                    if 'SIDE_WALL_EXPOSURE_SCOPE_UNRESOLVED' not in local_reasons:
                        local_reasons.append('SIDE_WALL_POLICY_DISTANCE_UNRESOLVED')
                hit = {'distance': float(a.distance(b)), 'source': list(a.coords[0]), 'target': list(b.coords[0])}
                record = _record(source, target, wall, rule, hit, required, local_reasons, policy,
                                 other.floor_nos, other, 'SHORTEST_BETWEEN_FULL_WALLS')
                checks.append(record)
                if stop_on_failure and record['model_status'] == 'FAIL':
                    complete = False
                    return finish()
    # Any unsupported internal courtyard / incomplete floor means the overall
    # model cannot claim PASS even if its individual exterior checks passed.
    if any('SAME_BUILDING_' in r or r.startswith(('INVALID_', 'FLOOR_', 'NO_USED_', 'RELATIVE_GROUND_')) for r in reasons):
        checks.append({'rule': 'BUILDING_SCOPE_UNRESOLVED', 'model_status': 'UNKNOWN', 'status': 'UNKNOWN',
                       'legal_status': 'UNKNOWN', 'unresolved_reasons': reasons})
    return finish()


def evaluate_building_separation(buildings: Sequence, policy, *, include_checks=True, stop_on_failure=False):
    """Return all unordered pairs and flattened per-directed-wall witnesses."""
    policy = _policy(policy)
    prepared = [prepare_building(b, numeric_tolerance_m=policy.numeric_tolerance_m) for b in buildings]
    pairs, complete = [], True
    for index, first in enumerate(prepared):
        for second in prepared[index+1:]:
            pair = evaluate_prepared_pair(first, second, policy, include_checks=include_checks,
                                          stop_on_failure=stop_on_failure)
            pairs.append(pair)
            if stop_on_failure and pair['model_status'] == 'FAIL':
                complete = False
                break
        if not complete:
            break
    issues = sorted({r for p in prepared for r in p.issues})
    model = _aggregate(pairs)
    if not pairs:
        model = 'UNKNOWN' if issues else 'NOT_APPLICABLE'
    legal = 'UNKNOWN' if issues or any(p['legal_status'] == 'UNKNOWN' for p in pairs) else model
    return {'version': VERSION, 'policy_profile': policy.profile, 'status': model, 'model_status': model,
            'legal_status': legal, 'complete': complete and all(p['complete'] for p in pairs),
            'pairs': pairs, 'checks': [c for p in pairs for c in p['checks']],
            'unresolved_reasons': sorted(set(issues+[r for p in pairs for r in p['unresolved_reasons']])),
            'unresolved_exceptions': sorted({r for p in pairs for r in p['unresolved_exceptions']}),
            'buildings': [{'id': p.id, 'wall_count': len(p.walls), 'used_footprint_count': len(p.footprints),
                           'issues': list(p.issues)} for p in prepared]}
