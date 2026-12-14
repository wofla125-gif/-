"""Own two-floor regression input, no implicit selection and no actual-site design."""
import copy
from shapely.geometry import box,LineString
from .parking_example import geo

def example(project,base,selection):
    c=base['input'];levels=[]
    for lid,z,x0,x1,rowx in [('B1',-3.,44.,144.,56.),('B2',-6.,182.,282.,194.)]:
        structure=copy.deepcopy(c['structure'])
        structure['grid']['foundation_bottom_m']=z-1
        structure['grid']['foundation_top_m']=z-.1
        for r in structure['reservations']:
            r['id']=lid+'_'+r['id'];r['z_bottom_m']+=z+3;r['z_top_m']+=z+3
        links=copy.deepcopy(c['core_connections'])
        for link in links:link['floor_z_m']=z
        # The existing rule's walking-distance bound remains authoritative.
        levels.append({'id':lid,'envelope':geo(box(0,0,360,100)),'floor_z_m':z,'ceiling_z_m':-.1 if lid=='B1' else -3.1,
          'structure':structure,'aisles':[{'id':lid+'_aisle','geometry':geo(box(x0-4,12,x1+5,29.3)),'direction':'BOTH'}],
          'walkway_geometry':copy.deepcopy(c['walkway_geometry']),'core_connections':links,
          'entry_point':[x0,20.],'exit_point':[x1,20.],
          'transit':{'start':[x0,20.,0.],'segments':[{'length_m':x1-x0,'gear':'FWD'}]},
          'rows':[{'id':lid+'_row','x_start_m':rowx,'front_y_m':29.3,'width_m':3.2,'depth_m':6.,'pitch_m':4.8,'count':15,
             'angle_deg':90,'aisle_id':lid+'_aisle','turn_radius_m':5.,'straight_approach_m':5.5,'rear_margin_m':.3,
             'walk_y_m':38.,'accessible_indices':[0],'ev_indices':[0,1,2],'access_width_m':1.2}]})
    from shapely.ops import unary_union
    for level in levels:
        walk=[box(5,37.4,350,38.6)]
        for link in level['core_connections']:walk.append(LineString([[link['walkway_point'][0],38.],link['walkway_point']]).buffer(.6,cap_style='square'))
        level['walkway_geometry']=geo(unary_union(walk))
    ramps=[]
    for rid,a,b,x0,x1,z0,z1 in [('R_in','GROUND','B1',6.,44.,0.,-3.),('R_12','B1','B2',144.,182.,-3.,-6.),('R_out','B2','GROUND',282.,346.,-6.,0.)]:
        ramps.append({'id':rid,'from_level':a,'to_level':b,'width_m':12.,'centerline':[[x0,20,z0],[x0+6,20,z0],[x1-6,20,z1],[x1,20,z1]]})
    cores={}
    for f in selection['scene']['floors']:
        for core in f['cores']:cores.setdefault((f['building_id'],core['id']),core)
    shafts=[{'id':f'shaft_{i}','building_id':bid,'core_id':cid,'geometry':core['geometry'],'z_bottom_m':-6.2,'z_top_m':0.,
       'landings':[{'level_id':lid,'point':[*core['entrance'],z]} for lid,z in [('GROUND',0.),('B1',-3.),('B2',-6.)]],
       'basis':'SYNTHETIC_ASSUMPTION','unknown_reason':'수직 예약/출입점 모델. 실제 계단·승강기·피난 설계 아님'} for i,((bid,cid),core) in enumerate(cores.items())]
    slabs=[];v=c['vehicle']
    for lid,z0,z1 in [('GROUND',-.1,0.),('B1',-3.1,-3.),('B2',-6.2,-6.)]:
        openings=[]
        for ramp in ramps:
            pieces=[]
            for a,b in zip(ramp['centerline'],ramp['centerline'][1:]):
                dx=b[0]-a[0];dz=b[2]-a[2];pitch=max(v['rear_overhang_m'],v['wheelbase_m']+v['front_overhang_m'])*abs(dz/dx)
                pad=(v['height_m']+v['clearance_m'])*abs(dz/dx)
                lo,hi=0.,1.;lower=z0-v['height_m']-v['clearance_m']-pitch;upper=z1+pitch
                if abs(dz)<1e-9:
                    if not lower<a[2]<upper:continue
                else:
                    ts=[(lower-a[2])/dz,(upper-a[2])/dz];lo=max(0,min(ts));hi=min(1,max(ts))
                if lo>=hi:continue
                pieces.append(box(a[0]+dx*lo-v['rear_overhang_m']-v['clearance_m']-pad-.01,14,
                                  a[0]+dx*hi+v['wheelbase_m']+v['front_overhang_m']+v['clearance_m']+pad+.01,26))
            if pieces:openings.append({'id':lid+'_'+ramp['id']+'_opening','kind':'RAMP','reference_id':ramp['id'],'geometry':geo(unary_union(pieces))})
        openings += [{'id':lid+'_'+s['id']+'_opening','kind':'CORE','reference_id':s['id'],'geometry':s['geometry']} for s in shafts]
        slabs.append({'id':lid+'_slab','level_id':lid,'geometry':geo(box(0,0,360,100)),'z_bottom_m':z0,'z_top_m':z1,'openings':openings})
    return {'expected_revision':project['revision'],'name':'SYNTHETIC_TEST 독립 2층 통합 시험','data_class':'SYNTHETIC_TEST',
       'base_context_id':base['id'],'base_context_sha256':base['sha256'],'source':copy.deepcopy(c['source']),
       'maximum_levels':3,'maximum_excavation_depth_m':7.5,'levels':levels,'ramps':ramps,'slabs':slabs,'core_shafts':shafts,
       'change_reason':'시험 2층·명시 램프/개구/수직 예약 연결 검증. 지상 선택 변경 없음'}
