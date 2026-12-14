from datetime import date
from typing import Annotated, Literal
from urllib.parse import urlsplit, parse_qs

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

PNU = Annotated[str, Field(pattern=r"^[0-9]{19}$")]


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ProjectFields(StrictInput):
    name: str = Field(min_length=1, max_length=120)
    input_address: str = Field(default='', max_length=300)
    selected_parcel_ids: list[PNU] = Field(default_factory=list, max_length=100)
    planned_use: str | None = Field(default=None, min_length=1, max_length=150)

    @model_validator(mode='after')
    def validate_site(self):
        if not self.input_address and not self.selected_parcel_ids:
            raise ValueError('주소를 입력하거나 지도에서 필지를 선택하세요.')
        if len(set(self.selected_parcel_ids)) != len(self.selected_parcel_ids):
            raise ValueError('중복 필지 ID는 저장할 수 없습니다.')
        return self


class ProjectCreate(ProjectFields):
    data_class: Literal['REAL', 'SYNTHETIC_TEST'] = 'REAL'


class ProjectUpdate(ProjectFields):
    expected_revision: int = Field(ge=1, strict=True)
    project_scope_confirmed: bool | None = Field(default=None, strict=True)


class SourceRecord(StrictInput):
    id: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=200)
    provider: str = Field(min_length=1, max_length=150)
    reference: str = Field(min_length=1, max_length=500)
    as_of: date | None = None
    as_of_unknown_reason: str = Field(default='자료 기준일 미확인', min_length=1, max_length=200)
    acquired_on: date
    retention: Literal['USER_OWNED', 'TRANSIENT_ONLY', 'UNKNOWN']
    rights_basis: str = Field(min_length=1, max_length=500)
    data_class: Literal['REAL', 'SYNTHETIC_TEST'] = 'REAL'
    source_accuracy_m: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    accuracy_unknown_reason: str = Field(default='원자료 정확도 미확인', min_length=1, max_length=200)

    @field_validator('reference')
    @classmethod
    def no_credentials(cls, value):
        parsed = urlsplit(value)
        if parsed.username or parsed.password or set(k.lower() for k in parse_qs(parsed.query)) & {'key', 'api_key', 'apikey', 'token', 'access_token'}:
            raise ValueError('인증정보가 있는 참조는 저장할 수 없습니다.')
        return value


class GeometryInput(StrictInput):
    format: Literal['GEOJSON_WGS84', 'PROJECTED_GEOMETRY_V1']
    crs: Literal['EPSG:4326', 'EPSG:5186', 'EPSG:5179']
    unit: Literal['degree', 'm']
    axis_order: Literal['xy']
    origin: tuple[float, float] = (0, 0)
    rotation_deg: float = Field(default=0, ge=-360, le=360, allow_inf_nan=False)


class AreaFeature(StrictInput):
    id: str = Field(min_length=1, max_length=100)
    source_id: str = Field(min_length=1, max_length=100)
    geometry: dict


class ParcelFeature(AreaFeature):
    pnu: PNU
    official_area_m2: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    official_area_reference: str | None = Field(default=None, min_length=1, max_length=500)


class BoundaryInput(StrictInput):
    expected_revision: int = Field(ge=1, strict=True)
    coordinates: GeometryInput
    sources: list[SourceRecord] = Field(min_length=1, max_length=200)
    parcels: list[ParcelFeature] = Field(min_length=1, max_length=100)
    exclusions: list[AreaFeature] = Field(default_factory=list, max_length=100)
    roads: list[AreaFeature] = Field(default_factory=list, max_length=100)
    surrounding: list[AreaFeature] = Field(default_factory=list, max_length=100)
    exclusions_status: Literal['UNKNOWN', 'REVIEWED'] = 'UNKNOWN'
    roads_status: Literal['UNKNOWN', 'REVIEWED'] = 'UNKNOWN'
    surrounding_status: Literal['UNKNOWN', 'REVIEWED'] = 'UNKNOWN'
    project_scope_confirmed: bool = Field(default=False, strict=True)
    change_reason: str = Field(min_length=1, max_length=500)
