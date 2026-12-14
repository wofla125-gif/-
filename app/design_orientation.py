"""User planning preference, evaluated per dwelling facade, never a legal rule."""
import math
from pyproj import Geod, Transformer

POLICY = {'version':'dwelling-southern-half-plane-2',
          'basis':'USER_INSTRUCTION_2026_10_30', 'facades':'ALL_PRIMARY_DAYLIGHT_PER_DWELLING',
          'allow_exact_east_west':True, 'north_component_max':0.,
          'numeric_tolerance':1e-10, 'legal_approval':False}


def north_at(site, crs):
    if crs == 'LOCAL_METRE':
        return (0., 1.)
    if site is None or crs not in ('EPSG:5186','EPSG:5179'):
        return None
    centre=site.centroid
    inverse=Transformer.from_crs(crs,'EPSG:4326',always_xy=True)
    forward=Transformer.from_crs('EPSG:4326',crs,always_xy=True)
    lon,lat=inverse.transform(centre.x,centre.y)
    lon2,lat2,_=Geod(ellps='WGS84').fwd(lon,lat,0.,10.)
    x,y=forward.transform(lon2,lat2)
    length=math.hypot(x-centre.x,y-centre.y)
    if not math.isfinite(length) or length==0:return None
    return ((x-centre.x)/length,(y-centre.y)/length)


def evaluate(template, rotation_deg, north=(0.,1.)):
    plans={p['id']:p for p in template['plans']}
    used={f['plan_id'] for f in template['floors']
          if f['kind']=='RESIDENTIAL' or plans[f['plan_id']]['units']}
    radians=math.radians(rotation_deg);c,s=math.cos(radians),math.sin(radians)
    rows=[]
    for pid in sorted(used):
        plan=plans[pid]
        for unit in plan['units']:
            faces=[f for f in plan['facades'] if f.get('unit_id')==unit['id'] and f['kind']=='PRIMARY_DAYLIGHT']
            if not faces:
                rows.append({'plan_id':pid,'unit_id':unit['id'],'facade_id':None,'status':'UNKNOWN','reason':'MISSING_PRIMARY_WINDOW'})
            for face in faces:
                normal=face.get('outward_normal');value=None;world=None
                if normal and north and math.hypot(*normal)>0:
                    length=math.hypot(*normal);x,y=normal[0]/length,normal[1]/length
                    world=[c*x-s*y,s*x+c*y]
                    value=sum(a*b for a,b in zip(world,north))/math.hypot(*north)
                rows.append({'plan_id':pid,'unit_id':unit['id'],'facade_id':face['id'],
                    'world_outward_normal':world,'north_component':value,
                    'status':'UNKNOWN' if value is None else 'FAIL' if value>POLICY['numeric_tolerance'] else 'PASS',
                    'reason':'MISSING_DIRECTION' if value is None else 'NORTHERN_COMPONENT' if value>POLICY['numeric_tolerance'] else 'SOUTH_EAST_WEST'})
    status='FAIL' if any(r['status']=='FAIL' for r in rows) else 'UNKNOWN' if not rows or any(r['status']=='UNKNOWN' for r in rows) else 'PASS'
    return {'policy':POLICY,'status':status,'north_vector':north,'facades':rows,
            'scope':'Every occupied plan with dwellings, every registered primary daylight facade',
            'legal_approval':False}
