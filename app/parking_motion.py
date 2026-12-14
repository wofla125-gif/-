"""Independent rear-axle constant-curvature integration with conservative swept bounds."""
import math
from shapely import affinity
from shapely.geometry import box
from shapely.ops import unary_union
from .geometry import GeometryError

def integrate(pose,distance,curvature):
    x,y,h=pose
    if abs(curvature)<1e-12:return (x+distance*math.cos(h),y+distance*math.sin(h),h)
    h2=h+curvature*distance
    return (x+(math.sin(h2)-math.sin(h))/curvature,y-(math.cos(h2)-math.cos(h))/curvature,h2)

def body(pose,vehicle):
    x,y,h=pose
    g=box(-vehicle.rear_overhang_m,-vehicle.width_m/2,vehicle.wheelbase_m+vehicle.front_overhang_m,vehicle.width_m/2)
    return affinity.translate(affinity.rotate(g,h,origin=(0,0),use_radians=True),x,y)

def trace(path,vehicle,budget):
    pose=tuple(path.start);samples=[];bounds=[];direction=[];curvature_ok=True
    radius=math.hypot(max(vehicle.rear_overhang_m,vehicle.wheelbase_m+vehicle.front_overhang_m)+vehicle.clearance_m,vehicle.width_m/2+vehicle.clearance_m)
    for segment in path.segments:
        k=segment.curvature_per_m
        curvature_ok &= abs(k)<=1/vehicle.minimum_rear_axle_radius_m+1e-10
        n=max(1,math.ceil(segment.length_m/.3),math.ceil(abs(k*segment.length_m)/.06))
        budget[0]+=n+1
        if budget[0]>30000:raise GeometryError('PARKING_RESOURCE_LIMIT','차량 궤적 표본 입력 한도를 초과했습니다.')
        signed=segment.length_m*(1 if segment.gear=='FWD' else -1);step=signed/n
        # Lipschitz bound for every body point between nearest samples:
        # |delta p| <= |ds|*(1 + farthest_corner_radius*|curvature|).
        pad=abs(step)/2*(1+radius*abs(k))
        for i in range(n+1):
            q=integrate(pose,step*i,k);g=body(q,vehicle)
            samples.append(g.buffer(vehicle.clearance_m,join_style='mitre'))
            bounds.append(g.buffer(vehicle.clearance_m+pad,join_style='mitre'))
            direction.append((q,1 if segment.gear=='FWD' else -1))
        pose=integrate(pose,signed,k)
    return {'end':pose,'samples':samples,'sweep':unary_union(bounds),'directions':direction,'curvature_ok':bool(curvature_ok)}
