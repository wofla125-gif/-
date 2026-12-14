"""Explicit synthetic polygons for independent P04 tests; never a real building design."""
import copy
from datetime import date

from shapely.geometry import box, mapping
from shapely.ops import unary_union


def geo(g):
    import json
    return json.loads(__import__('json').dumps(mapping(g)))


def packet(top_exception=False):
    w = 29.4
    core = {'id': 'core', 'geometry': geo(box(0,20,3,21)), 'stairs': geo(box(.1,20.1,1.4,20.4)),
            'elevators': [geo(box(.1,20.6,1.4,20.9))], 'entrance': [3,20.5], 'basement_anchor': [2,20.5],
            'basement_level_m': None, 'unknown_reason': '합성 도형 시험 · 실제 지하 연결 미검토'}
    def plan(pid, residential=True, remove=()):
        units = []
        if residential:
            for label, number, low, high in [('84',7,0,20), ('59',3,21,27)]:
                for i in range(number):
                    uid = 'u'+label+'_'+str(i)
                    if uid in remove:
                        continue
                    x0,x1 = round(w*i/number,8),round(w*(i+1)/number,8)
                    shape = box(x0,low,x1,high); x = (x0+x1)/2; y = 20 if label=='84' else 21
                    units.append({'id': uid, 'type_label': label, 'geometry': geo(shape), 'exclusive_area_m2': shape.area,
                                  'core_id': 'core', 'entrance': [x,y], 'access_path': [[x,y],[x,20.5],[3,20.5]]})
        from shapely.geometry import shape
        common = box(0,0,w,27).difference(unary_union([box(0,20,3,21)]+[shape(u['geometry']) for u in units]))
        facades = []
        for u in units:
            g = shape(u['geometry']); x0,y0,x1,y1 = g.bounds
            y = 0 if u['type_label']=='84' else 27
            facades.append({'id': 'win_'+u['id'], 'kind':'PRIMARY_DAYLIGHT', 'unit_id':u['id'],
                            'points':[[x0,y],[x1,y]], 'outward_normal':[0,-1 if y==0 else 1]})
        # Opaque segments cover the remainder, including absent top-floor units.
        from shapely.geometry import LineString
        remaining = box(0,0,w,27).boundary.difference(unary_union([LineString(f['points']) for f in facades]))
        segments = list(remaining.geoms) if hasattr(remaining,'geoms') else [remaining]
        for i,segment in enumerate(segments):
            coords = list(segment.coords)
            for j in range(len(coords)-1):
                facades.append({'id':f'wall_{i}_{j}','kind':'OPAQUE','points':[coords[j],coords[j+1]]})
        return {'id': pid, 'name':'SYNTHETIC_TEST '+pid, 'outline':geo(box(0,0,w,27)), 'units':units, 'cores':[copy.deepcopy(core)],
                'parts':[{'id':'common','kind':'COMMON','geometry':geo(common)}], 'facades':facades,
                'building_entrances':[[w,20.5]], 'area_schedule':{'exclusive_m2':sum(u['exclusive_area_m2'] for u in units),
                'shared_m2':3+common.area,'service_m2':0,'outline_m2':w*27,'reference':'SYNTHETIC_TEST independent rectangle areas'}}
    plans = [plan('PILOTIS',False),plan('TYPICAL')]
    if top_exception:
        plans.append(plan('TOP',True,('u59_0','u84_0')))
    return {'template_key':'synthetic_A','name':'SYNTHETIC_TEST floor ledger','data_class':'SYNTHETIC_TEST','unit':'m','axis_order':'xy','north_direction':[0,1],
            'elevation_datum':'SYNTHETIC_TEST local first-floor zero, not a site elevation',
            'source':{'id':'owned','title':'SYNTHETIC_TEST manually specified rectangles','provider':'직접 작성 합성 시험',
            'reference':'local-synthetic-test-only','as_of':date.today().isoformat(),'acquired_on':date.today().isoformat(),
            'retention':'USER_OWNED','rights_basis':'기능 시험을 위해 직접 작성. 실제 건축 설계·검토 자료가 아님','data_class':'SYNTHETIC_TEST',
            'source_accuracy_m':0,'accuracy_unknown_reason':'직접 정의한 합성 좌표에 한해 정확한 산술값 사용'},
            'drawing_review':{'status':'OWNER_REVIEWED','reviewer':'SYNTHETIC_TEST fixture author','reviewed_on':date.today().isoformat(),
                              'original_sha256':'0'*64,'note':'합성 산술 시험에만 사용하는 검토 메타데이터. 실제 도면 검토 아님'},
            'plans':plans,'floors':[{'floor_no':i,'kind':'PILOTIS' if i==1 else 'RESIDENTIAL',
                'plan_id':'PILOTIS' if i==1 else 'TOP' if i==3 and top_exception else 'TYPICAL',
                'elevation_m':(i-1)*3,'height_m':3} for i in [1,2,3]],'change_reason':'SYNTHETIC_TEST independent known areas'}
