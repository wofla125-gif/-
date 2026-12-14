"""P09 finite integration input: every floor, slab and connection has its own identity/z."""
from typing import Literal
from pydantic import Field
from .models import StrictInput,SourceRecord
from .parking_models import N,Pos,XYZ,XY,Structure,Aisle,CoreConnection,Candidate,Row,DrivePath
from .building_library import ID

class Floor(StrictInput):
    id:ID
    envelope:dict
    floor_z_m:N
    ceiling_z_m:N
    structure:Structure
    aisles:list[Aisle]=Field(min_length=1,max_length=20)
    walkway_geometry:dict
    core_connections:list[CoreConnection]=Field(max_length=100)
    entry_point:XY
    exit_point:XY
    transit:DrivePath|None=None
    rows:list[Row]=Field(default_factory=list,max_length=2)
    candidate:Candidate|None=None

class LevelRamp(StrictInput):
    id:ID
    from_level:ID
    to_level:ID
    width_m:Pos
    centerline:list[XYZ]=Field(min_length=2,max_length=12)

class Opening(StrictInput):
    id:ID
    kind:Literal['RAMP','CORE']
    reference_id:ID
    geometry:dict

class Slab(StrictInput):
    id:ID
    level_id:ID # GROUND or floor id; top face is that floor's elevation
    geometry:dict
    z_bottom_m:N
    z_top_m:N
    openings:list[Opening]=Field(default_factory=list,max_length=120)

class Landing(StrictInput):
    level_id:ID
    point:XYZ

class CoreShaft(StrictInput):
    id:ID
    building_id:ID
    core_id:ID
    geometry:dict
    z_bottom_m:N
    z_top_m:N
    landings:list[Landing]=Field(min_length=2,max_length=5)
    basis:Literal['SYNTHETIC_ASSUMPTION','OWNER_REVIEWED_PLANNING','GENERATED_PLANNING_PROPOSAL']
    unknown_reason:str=Field(min_length=1,max_length=500)

class IntegrationInput(StrictInput):
    expected_revision:int=Field(ge=1)
    name:str=Field(min_length=1,max_length=120)
    data_class:Literal['REAL','SYNTHETIC_TEST']
    base_context_id:ID
    base_context_sha256:str=Field(pattern=r'^[a-f0-9]{64}$')
    source:SourceRecord
    maximum_levels:int|None=Field(default=None,ge=1,le=4)
    maximum_excavation_depth_m:Pos|None=None
    levels:list[Floor]=Field(min_length=1,max_length=4)
    ramps:list[LevelRamp]=Field(max_length=12)
    slabs:list[Slab]=Field(max_length=5)
    core_shafts:list[CoreShaft]=Field(max_length=100)
    change_reason:str=Field(min_length=1,max_length=500)
