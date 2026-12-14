"""Architectural review drawings from the independent evaluator's geometry.

No statutory ratios are inferred from floor outlines. Display zones are finite
self-height normal strips, not sunlight, setbacks, or full separation approval.
"""
from shapely.geometry import Polygon, mapping
from shapely.ops import unary_union
from .geometry import canonical_hash
from .lh_guidance import drawing_checklist

VERSION='architectural-plan-1'


def point(g):
    return list(g.representative_point().coords[0])


def components(plan, polygon, move):
    rows=[]
    for kind,element in ([('UNIT',u) for u in plan['units']]+[('CORE',c) for c in plan['cores']]+
                         [(p['kind'],p) for p in plan['parts']]):
        g=move(polygon(element['geometry']))
        rows.append({'id':element['id'],'kind':kind,'type_label':element.get('type_label'),
                     'geometry':mapping(g),'label_point':point(g)})
    for core in plan['cores']:
        details=([('STAIR',core['id']+'/stairs',core['stairs'])] if core.get('stairs') else [])
        details += [('ELEVATOR',core['id']+'/elevator/'+str(i),g) for i,g in enumerate(core.get('elevators',[]))]
        for kind,identity,raw in details:
            g=move(polygon(raw))
            rows.append({'id':identity,'kind':kind,'type_label':None,'geometry':mapping(g),'label_point':point(g)})
    return rows


def drawing(world, floors, dwellings, site, buildable, crs, placements, versions, profile, separation):
    buildings=[]
    for i,w in enumerate(world):
        plans=w['drawing_plans']
        chosen=max(plans,key=lambda p:(p['residential_floor_count'],len(p['floor_nos']),p['id']))
        buildings.append({'id':w['id'],'label':str(101+i)+'동','template_version_id':w['template_version_id'],
                          'geometry':mapping(w['geometry']),'label_point':point(w['geometry']),
                          'height_m':w['height_m'],'storeys':w['storeys'],
                          'total_units':sum(d['building_id']==w['id'] for d in dwellings),
                          'representative_plan_id':chosen['id'],'plans':plans})
    site_area=site.area if site is not None else None
    envelope=unary_union([w['geometry'] for w in world]).area
    floor_area=sum(f['outline_area_m2'] for f in floors)
    zones=[]
    if profile and profile['daylight_height_ratio'] is not None:
        from .separation_bridge import building
        for placement in placements:
            b=building(placement,versions)
            for w in b.walls:
                if w.kind!='DAYLIGHT':continue
                height=w.top_m-b.height_reference_elevation_m
                distance=height*profile['daylight_height_ratio']
                if distance<=0:continue
                a,z=list(w.line.coords);dx,dy=w.normal[0]*distance,w.normal[1]*distance
                area=Polygon([a,z,(z[0]+dx,z[1]+dy),(a[0]+dx,a[1]+dy)])
                if area.is_empty or area.area<=1e-8:continue
                zones.append({'id':b.id+'/'+w.id,'building_id':b.id,'geometry':mapping(area),
                              'height_m':height,'required_distance_m':distance,'kind':'DAYLIGHT_SELF_HEIGHT',
                              'legal_status':'UNKNOWN'})
    result={'version':VERSION,'site':mapping(site) if site is not None else None,
            'buildable':mapping(buildable) if buildable is not None else None,'coordinate_system':crs,
            'metrics':{'total_units':len(dwellings),'building_count':len(world),
                       'min_storeys':min(w['storeys'] for w in world),'max_storeys':max(w['storeys'] for w in world),
                       'model_site_area_m2':site_area,'model_footprint_coverage_pct':envelope/site_area*100 if site_area else None,
                       'model_floor_outline_ratio_pct':floor_area/site_area*100 if site_area else None,
                       'regulatory_coverage_pct':None,'regulatory_far_pct':None,'parking_required':None,'parking_supply':None},
            'buildings':buildings,'separation_zones':zones,
            'measurements':[c for c in (separation or {}).get('checks',[]) if c.get('geometry_witness')],
            'measurement_omitted_count':(separation or {}).get('omitted_check_count',0),
            'sources':profile.get('sources',[]) if profile else [],'legal_status':'UNKNOWN',
            'guidance':drawing_checklist(),
            'notes':['색 영역은 채광벽 자체 높이 기준의 직각 검토영역이며 일조 그림자나 법정 건축 가능 영역이 아닙니다. 상대 동의 부분 높이는 별도 거리 검사에 포함됩니다.',
                     '형상 면적 지표는 필로티를 포함한 등록 층 외곽을 사용합니다. 법정 건폐율·용적률이 아니며, 미정 건축선·도로·조경·주차를 임의로 그리지 않습니다.',
                     '동 번호는 이번 배치의 표시 번호입니다. 등록 주동의 층별 형상을 사용하며 화면의 층 선택은 설계 변경이 아닙니다.',
                     '표시층을 바꾸어도 거리 측정과 채광벽 검토영역은 전체 등록 층을 대상으로 합니다.']}
    result['sha256']=canonical_hash(result)
    return result
