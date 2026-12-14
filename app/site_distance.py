"""Source-bound conditional distance calculations, independent of acquisition/AI.

No statutory defaults: a reviewed caller supplies boundary, datum and coefficients.
General cases only; ground slopes, shifted boundary exceptions and legal applicability
must be resolved before creating the policy. Legal certification always stays UNKNOWN.
"""
import math
from typing import Literal
from pydantic import Field,model_validator,field_validator
from shapely import affinity
from shapely.geometry import shape,box,mapping
from .models import StrictInput
from .building_separation import prepare_building,evaluate_building_separation,SeparationPolicy,_points
from .design_orientation import north_at

VERSION='site-distance-contract-1'
TOL=1e-7


class HeightBand(StrictInput):
    upper_height_m:float|None=Field(default=None,gt=0,le=10000,allow_inf_nan=False)
    minimum_distance_m:float=Field(ge=0,le=10000,allow_inf_nan=False)
    height_ratio:float=Field(ge=0,le=100,allow_inf_nan=False)


class DistancePolicy(StrictInput):
    elevation_coordinate_system:str|None=Field(default=None,min_length=1,max_length=200)
    model:Literal['FULL_PART_HEIGHT_GENERAL_CASE']
    ground_model:Literal['COMMON_HORIZONTAL_DATUM']
    reference_elevation_m:float=Field(ge=-10000,le=10000,allow_inf_nan=False)
    datum_review:str=Field(min_length=1,max_length=1000)
    boundary_review:str=Field(min_length=1,max_length=1000)
    legal_boundary_geometry:dict
    bands:list[HeightBand]=Field(min_length=1,max_length=10)

    @field_validator('legal_boundary_geometry')
    @classmethod
    def valid_geometry(cls,value):
        g=shape(value)
        if g.geom_type not in ('Polygon','MultiPolygon') or g.is_empty or not g.is_valid:raise ValueError('유효한 이격 검토 경계 영역이 필요합니다.')
        points=_points(g)
        if len(points)>10000 or any(len(p)!=2 or any(not math.isfinite(v) or abs(v)>10000000 for v in p) for p in points):raise ValueError('경계 좌표·정점 한도를 확인하세요.')
        return mapping(g)

    @model_validator(mode='after')
    def full_monotone_bands(self):
        if self.bands[-1].upper_height_m is not None:raise ValueError('마지막 높이 구간은 상한 없이 명시해야 합니다.')
        for left,right in zip(self.bands,self.bands[1:]):
            h=left.upper_height_m
            if h is None or right.upper_height_m is not None and right.upper_height_m<=h:raise ValueError('높이 구간이 순서대로 이어져야 합니다.')
            if max(left.minimum_distance_m,left.height_ratio*h)>max(right.minimum_distance_m,right.height_ratio*h)+TOL:
                raise ValueError('현재 일반모델은 높이에 따라 이격이 감소하는 특례를 지원하지 않습니다.')
        return self


class BetweenBuildingsPolicy(StrictInput):
    elevation_coordinate_system:str|None=Field(default=None,min_length=1,max_length=200)
    model:Literal['FULL_PART_HEIGHT_GENERAL_CASE']
    ground_model:Literal['COMMON_HORIZONTAL_DATUM']
    reference_elevation_m:float=Field(ge=-10000,le=10000,allow_inf_nan=False)
    datum_review:str=Field(min_length=1,max_length=1000)
    daylight_height_ratio:float=Field(ge=0,le=100,allow_inf_nan=False)
    no_daylight_to_side_m:float=Field(ge=0,le=10000,allow_inf_nan=False)
    side_to_side_m:float=Field(ge=0,le=10000,allow_inf_nan=False)


POLICY_MODELS={'DAYLIGHT_BOUNDARY':DistancePolicy,'NORTH_SUNLIGHT':DistancePolicy,'BUILDING_SEPARATION':BetweenBuildingsPolicy}


def required_distance(policy,height):
    for band in policy.bands:
        if band.upper_height_m is None or height<=band.upper_height_m:
            return max(band.minimum_distance_m,band.height_ratio*height)
    raise ValueError('Incomplete bands')


def directional_clearance(line,region,direction):
    """Exact linear projection of the full wall onto the first boundary.

    Coordinates (s,t) mean wall position s plus displacement t in direction.
    Clipping the boundary to 0<=s<=wall.length, t>=0 avoids centre-ray sampling.
    Holes, diagonal boundaries and concave indentations remain obstacles.
    """
    a,b=list(line.coords);length=line.length
    dx,dy=direction;norm=math.hypot(dx,dy)
    if not norm or length<=TOL:return None
    dx,dy=dx/norm,dy/norm;tx,ty=(b[0]-a[0])/length,(b[1]-a[1])/length
    det=tx*dy-ty*dx
    if abs(det)<1e-10:return None
    if not region.covers(line):return {'distance_m':0.,'witness':None,'reason':'SOURCE_WALL_OUTSIDE_REVIEWED_REGION'}
    local=affinity.affine_transform(affinity.translate(region.boundary,-a[0],-a[1]),[dy/det,-dx/det,-ty/det,tx/det,0,0])
    clipped=local.intersection(box(0.,0.,length,max(1.,local.bounds[3]+1.)))
    if clipped.is_empty:return None
    s,t=min(_points(clipped),key=lambda p:(p[1],p[0]))[:2]
    start=[a[0]+s*tx,a[1]+s*ty];end=[start[0]+t*dx,start[1]+t*dy]
    return {'distance_m':max(0.,float(t)),'witness':{'type':'LineString','coordinates':[start,end]},'reason':'FULL_WALL_DIRECTIONAL_BOUNDARY'}


def boundary_checks(prepared,policy,kind,crs):
    region=shape(policy.legal_boundary_geometry);checks=[];issues=[]
    for building in prepared:
        direction=north_at(building.footprint,crs) if kind=='NORTH_SUNLIGHT' else None
        if kind=='NORTH_SUNLIGHT' and direction is None:issues.append('TRUE_NORTH_UNRESOLVED');continue
        if building.footprint.is_empty or not region.covers(building.footprint):
            checks.append({'building_id':building.id,'model_status':'FAIL','reason':'BUILDING_OUTSIDE_REVIEWED_DISTANCE_REGION'});continue
        issues.extend(i for i in building.issues if i in ('INVALID_BUILDING_INPUT','NO_USED_FLOOR_GEOMETRY','FLOOR_GEOMETRY_OR_HEIGHT_UNRESOLVED','INVALID_USED_FLOOR_GEOMETRY'))
        for wall in building.walls:
            if kind=='NORTH_SUNLIGHT':
                if sum(a*b for a,b in zip(wall.normal,direction))<=1e-10:continue
                vector=direction
            else:
                if wall.kind=='UNKNOWN':issues.append('DAYLIGHT_WALL_CLASSIFICATION_UNRESOLVED');continue
                if wall.kind!='DAYLIGHT':continue
                vector=wall.normal
            height=wall.top_m-policy.reference_elevation_m
            if height<=0:issues.append('HEIGHT_AT_OR_BELOW_REVIEWED_DATUM');continue
            required=required_distance(policy,height);measured=directional_clearance(wall.line,region,vector)
            if measured is None:issues.append('DIRECTIONAL_BOUNDARY_UNRESOLVED');continue
            checks.append({'building_id':building.id,'wall_id':wall.id,'floor_nos':list(wall.floor_nos),
                'part_height_m':height,'direction':list(vector),'required_distance_m':required,
                'measured_distance_m':measured['distance_m'],'geometry_witness':measured['witness'],
                'model_status':'PASS' if measured['distance_m']+TOL>=required else 'FAIL','reason':measured['reason']})
    status='FAIL' if any(c['model_status']=='FAIL' for c in checks) else 'UNKNOWN' if issues or not checks else 'PASS'
    return {'version':VERSION,'kind':kind,'model_status':status,'legal_status':'UNKNOWN','check_count':len(checks),
        'checks':sorted(checks,key=lambda c:c['model_status']!='FAIL')[:24],'omitted_check_count':max(0,len(checks)-24),
        'unresolved_reasons':sorted(set(issues)),'scope':'전체 벽면·부분별 최고점의 수평 일반모델. 예외·고저차·법정 산입 자동 판정 아님'}


def evaluate(placements,versions,decision,crs):
    kind=decision['kind'];policy=POLICY_MODELS[kind].model_validate(decision['policy'])
    by_id={v['id']:v['input'] for v in versions};prepared=[]
    for placement in placements:
        prepared.append(prepare_building({'id':placement['id'],'template':by_id[placement['template_version_id']],
            'placement':placement,'height_reference_elevation_m':policy.reference_elevation_m,'height_reference_verified':True}))
    if kind!='BUILDING_SEPARATION':return boundary_checks(prepared,policy,kind,crs)
    result=evaluate_building_separation(prepared,SeparationPolicy(daylight_height_ratio=policy.daylight_height_ratio,
        no_daylight_to_side_m=policy.no_daylight_to_side_m,side_to_side_m=policy.side_to_side_m,
        profile='OWNER_REVIEWED_GENERAL_CASE',relative_ground_verified=True,legal_scope_verified=False))
    checks=result['checks']
    return {'version':VERSION,'kind':kind,'model_status':result['model_status'],'legal_status':'UNKNOWN','check_count':len(checks),
        'checks':sorted(checks,key=lambda c:c['model_status']!='FAIL')[:24],'omitted_check_count':max(0,len(checks)-24),
        'unresolved_reasons':result['unresolved_reasons'],'scope':'검토한 배율·부분 높이의 일반 인동거리 모델. 특례·법적 적합 확정 아님'}
