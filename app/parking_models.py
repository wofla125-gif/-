"""Explicit single-level parking inputs. Test assumptions are not statutory rules."""
from typing import Annotated,Literal
from datetime import date
from pydantic import Field,model_validator
from .models import StrictInput,SourceRecord
from .building_library import ID
from .evaluation import Evidence

N=Annotated[float,Field(allow_inf_nan=False,ge=-10000000,le=10000000)]
Pos=Annotated[float,Field(gt=0,le=1000,allow_inf_nan=False)]
XY=tuple[N,N]
XYZ=tuple[N,N,N]

class Vehicle(StrictInput):
    width_m:Pos
    wheelbase_m:Pos
    front_overhang_m:Pos
    rear_overhang_m:Pos
    height_m:Pos
    minimum_rear_axle_radius_m:Pos
    clearance_m:float=Field(ge=0,le=2,allow_inf_nan=False)

class SpaceRule(StrictInput):
    kind:Literal['GENERAL','ACCESSIBLE','EV']
    width_m:Pos
    depth_m:Pos
    access_width_m:float=Field(default=0,ge=0,le=10,allow_inf_nan=False)
    equipment_width_m:Pos|None=None
    equipment_depth_m:Pos|None=None
    equipment_reach_m:Pos|None=None
    evidence:Evidence

class Assumptions(StrictInput):
    basis:Literal['SYNTHETIC_ASSUMPTION']
    spaces:list[SpaceRule]=Field(min_length=1,max_length=3)
    minimum_aisle_width_m:Pos
    minimum_headroom_m:Pos
    maximum_ramp_slope:float=Field(gt=0,le=.5,allow_inf_nan=False)
    maximum_grade_break:float=Field(gt=0,le=.5,allow_inf_nan=False)
    minimum_walkway_width_m:Pos
    maximum_walk_distance_m:Pos
    evidence:Evidence

    @model_validator(mode='after')
    def unique(self):
        if len({s.kind for s in self.spaces})!=len(self.spaces):raise ValueError('중복 종류 규칙')
        return self

class Reservation(StrictInput):
    id:ID
    kind:Literal['COLUMN','WALL','FOUNDATION','BEAM','EQUIPMENT','OTHER']
    geometry:dict
    z_bottom_m:N
    z_top_m:N

class Grid(StrictInput):
    x_positions_m:list[N]=Field(min_length=1,max_length=20)
    y_positions_m:list[N]=Field(min_length=1,max_length=20)
    column_width_m:Pos
    column_depth_m:Pos
    foundation_width_m:Pos
    foundation_depth_m:Pos
    foundation_bottom_m:N
    foundation_top_m:N

class Structure(StrictInput):
    status:Literal['ASSUMPTION']
    reference:str=Field(min_length=1,max_length=300)
    author:str=Field(min_length=1,max_length=100)
    grid:Grid|None=None
    reservations:list[Reservation]=Field(default_factory=list,max_length=200)
    transfer_review:Literal['UNKNOWN']='UNKNOWN'
    unknown_reason:str=Field(min_length=1,max_length=500)

class Ramp(StrictInput):
    id:ID
    role:Literal['ENTRY','EXIT']
    centerline:list[XYZ]=Field(min_length=2,max_length=12)
    width_m:Pos
    opening_geometry:dict|None=None

class Aisle(StrictInput):
    id:ID
    geometry:dict
    direction:Literal['BOTH','EAST','WEST']

class CoreConnection(StrictInput):
    building_id:ID
    core_id:ID
    floor_z_m:N
    walkway_point:XY
    review:Literal['SYNTHETIC_ASSUMPTION','OWNER_REVIEWED_PLANNING','GENERATED_PLANNING_PROPOSAL']

class RealParkingPolicy(Assumptions):
    """Reviewed dimensional planning input, distinct from test assumptions and law approval."""
    basis:Literal['OWNER_REVIEWED_PLANNING']
    selected_layout_sha256:str=Field(pattern=r'^[a-f0-9]{64}$')
    source:SourceRecord
    reviewer:str=Field(min_length=1,max_length=100)
    scope_review:str=Field(min_length=1,max_length=1000)
    reviewed_on:date|None=None
    effective_from:date|None=None
    effective_to:date|None=None
    parcel_ids:list[str]=Field(default_factory=list,max_length=100)
    legal_status:Literal['UNKNOWN']='UNKNOWN'

class ParkingContextInput(StrictInput):
    expected_revision:int=Field(ge=1)
    selected_layout_id:ID
    selected_layout_version:int=Field(ge=1)
    selected_layout_sha256:str=Field(pattern=r'^[a-f0-9]{64}$')
    name:str=Field(min_length=1,max_length=120)
    data_class:Literal['REAL','SYNTHETIC_TEST']
    unit:Literal['m']='m'
    axis_order:Literal['xy']='xy'
    coordinate_system:str=Field(min_length=1,max_length=50)
    source:SourceRecord
    envelope:dict|None=None
    floor_z_m:N|None=None
    ceiling_z_m:N|None=None
    ground_z_m:N|None=None
    maximum_depth_m:Pos|None=None
    vehicle:Vehicle|None=None
    assumptions:Assumptions|None=None
    real_policy:RealParkingPolicy|None=None
    structure:Structure|None=None
    ramps:list[Ramp]=Field(default_factory=list,max_length=2)
    aisles:list[Aisle]=Field(default_factory=list,max_length=20)
    walkway_geometry:dict|None=None
    core_connections:list[CoreConnection]|None=Field(default=None,max_length=100)
    unknown_reason:str=Field(min_length=1,max_length=500)
    change_reason:str=Field(min_length=1,max_length=500)

class Segment(StrictInput):
    length_m:float=Field(gt=0,le=1000,allow_inf_nan=False)
    curvature_per_m:float=Field(default=0,ge=-2,le=2,allow_inf_nan=False)
    gear:Literal['FWD','REV']='FWD'

class DrivePath(StrictInput):
    start:tuple[N,N,N] # rear axle x/y, heading radians
    segments:list[Segment]=Field(min_length=1,max_length=20)

class Stall(StrictInput):
    id:ID
    geometry:dict
    kinds:list[Literal['GENERAL','ACCESSIBLE','EV']]=Field(min_length=1,max_length=3)
    aisle_id:ID
    access_geometry:dict|None=None
    charger_geometry:dict|None=None
    walk_path:list[XY]|None=Field(default=None,max_length=20)
    core_building_id:ID|None=None
    core_id:ID|None=None
    entry:DrivePath|None=None
    exit:DrivePath|None=None

class Row(StrictInput):
    id:ID
    x_start_m:N
    front_y_m:N
    width_m:Pos
    depth_m:Pos
    pitch_m:Pos
    count:int=Field(ge=1,le=30)
    angle_deg:Literal[90]=90
    aisle_id:ID
    turn_radius_m:Pos
    straight_approach_m:Pos
    rear_margin_m:Pos
    walk_y_m:N
    accessible_indices:list[int]=Field(default_factory=list,max_length=30)
    ev_indices:list[int]=Field(default_factory=list,max_length=30)
    access_width_m:Pos

class Candidate(StrictInput):
    name:str=Field(min_length=1,max_length=120)
    generator:str=Field(min_length=1,max_length=80)
    stalls:list[Stall]=Field(max_length=60)
    row_inputs:list[Row]|None=Field(default=None,max_length=2)

class GenerateInput(StrictInput):
    context_id:ID
    context_sha256:str=Field(pattern=r'^[a-f0-9]{64}$')
    rows:list[Row]=Field(min_length=1,max_length=2)

class PlanInput(StrictInput):
    expected_revision:int=Field(ge=1)
    context_id:ID
    context_sha256:str=Field(pattern=r'^[a-f0-9]{64}$')
    candidate:Candidate
