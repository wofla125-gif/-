"""Own bounded synthetic parking input. Never changes or creates a ground selection."""
import json
from shapely.geometry import box,LineString,mapping,shape
from shapely.ops import unary_union

def geo(g):return json.loads(json.dumps(mapping(g)))

def example(project,selection):
    evidence={'reference':'local-synthetic-p08','reference_date':'2026-10-22','scope':'SYNTHETIC_TEST 회귀 모델에만 적용. 법정 치수 아님',
              'procedure':'실측 형상·상수 곡률 차체 포락선·구조 예약·고정 코어 보행 연결·고유 ID로 검사'}
    cores={}
    for f in selection['scene']['floors']:
        for c in f['cores']:cores.setdefault((f['building_id'],c['id']),c)
    max_x=max([180.]+[c['entrance'][0]+5 for c in cores.values()]);max_y=max([70.]+[c['entrance'][1]+5 for c in cores.values()])
    envelope=box(0,0,max_x,max_y)
    if selection['scene']['site']:envelope=envelope.intersection(shape(selection['scene']['site']))
    walk=[box(5,37.4,max(145,max_x-5),38.6)];connections=[]
    for (bid,cid),c in cores.items():
        point=c['entrance']
        connections.append({'building_id':bid,'core_id':cid,'floor_z_m':-3.,'walkway_point':point,'review':'SYNTHETIC_ASSUMPTION'})
        walk.append(LineString([[point[0],38.],point]).buffer(.6,cap_style='square'))
    context={'selected_layout_id':selection['id'],'selected_layout_version':selection['version'],'selected_layout_sha256':selection['sha256'],
      'name':'SYNTHETIC_TEST 단층 주차 입력','data_class':'SYNTHETIC_TEST','unit':'m','axis_order':'xy','coordinate_system':selection['site_reference']['coordinate_system'],
      'source':{'id':'p08_owned','title':'독자 작성 지하 형상·차량·시험 가정','provider':'프로젝트 자체 작성','reference':'local-synthetic-p08',
                'as_of':'2026-10-22','acquired_on':'2026-10-22','retention':'USER_OWNED','rights_basis':'기능 회귀를 위해 직접 작성. 실대지·법규·구조 설계 아님',
                'data_class':'SYNTHETIC_TEST','source_accuracy_m':0},
      'envelope':geo(envelope),'floor_z_m':-3.,'ceiling_z_m':-.1,'ground_z_m':0.,'maximum_depth_m':4.,
      'vehicle':{'width_m':1.8,'wheelbase_m':2.6,'front_overhang_m':.9,'rear_overhang_m':.9,'height_m':1.7,'minimum_rear_axle_radius_m':5.,'clearance_m':.15},
      'assumptions':{'basis':'SYNTHETIC_ASSUMPTION','spaces':[{'kind':k,'width_m':3.2 if k=='ACCESSIBLE' else 2.8,'depth_m':5.5,'access_width_m':1.2 if k=='ACCESSIBLE' else 0,'evidence':evidence,
          **({'equipment_width_m':.5,'equipment_depth_m':.5,'equipment_reach_m':1.} if k=='EV' else {})} for k in ['GENERAL','ACCESSIBLE','EV']],
                     'minimum_aisle_width_m':6.,'minimum_headroom_m':2.2,'maximum_ramp_slope':.13,'maximum_grade_break':.13,
                     'minimum_walkway_width_m':.8,'maximum_walk_distance_m':200.,'evidence':evidence},
      'structure':{'status':'ASSUMPTION','reference':'local-synthetic-p08-grid','author':'시험 자료 작성자','grid':{'x_positions_m':[20.,60.,100.,140.],'y_positions_m':[60.],
                   'column_width_m':.6,'column_depth_m':.6,'foundation_width_m':2.,'foundation_depth_m':2.,'foundation_bottom_m':-4.,'foundation_top_m':-3.1},
                   'reservations':[],'transfer_review':'UNKNOWN','unknown_reason':'실구조·지반·하중 전달·전이 검토 없음'},
      'ramps':[{'id':'ramp_in','role':'ENTRY','centerline':[[6.,20.,0.],[32.,20.,-3.]],'width_m':12.,'opening_geometry':geo(box(0,14,38,26))},
               {'id':'ramp_out','role':'EXIT','centerline':[[148.,20.,-3.],[174.,20.,0.]],'width_m':12.,'opening_geometry':geo(box(142,14,180,26))}],
      'aisles':[{'id':'aisle_1','geometry':geo(box(32,12,148,29.3)),'direction':'BOTH'}],
      'walkway_geometry':geo(unary_union(walk)),'core_connections':connections,
      'unknown_reason':'실대지·법규·실차량·지반·상세 안전 검수 전 시험 가정','change_reason':'고정 지상을 수정하지 않는 독립 주차 회귀'}
    rows=[{'id':'row_1','x_start_m':44.,'front_y_m':29.3,'width_m':3.2,'depth_m':6.,'pitch_m':4.8,'count':18,'angle_deg':90,
           'aisle_id':'aisle_1','turn_radius_m':5.,'straight_approach_m':5.5,'rear_margin_m':.3,'walk_y_m':38.,'accessible_indices':[0],
           'ev_indices':[0,1,2],'access_width_m':1.2}]
    return {'context':context,'rows':rows}
