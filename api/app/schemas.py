from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class DemandProfileBin(BaseModel):
    from_time: datetime
    to_time: datetime
    veh_per_hour: float = Field(ge=0)

    @field_validator("to_time")
    @classmethod
    def validate_profile_window(cls, to_time: datetime, values: dict) -> datetime:
        from_time = values.data.get("from_time")
        if from_time and to_time <= from_time:
            raise ValueError("profile.to_time must be after from_time")
        return to_time


class DemandCreate(BaseModel):
    origin: tuple[float, float]
    destination: tuple[float, float]
    start_time: datetime
    end_time: datetime
    bin_minutes: int = Field(default=5, ge=1, le=60)
    profile: list[DemandProfileBin]

    @field_validator("end_time")
    @classmethod
    def validate_window(cls, end_time: datetime, values: dict) -> datetime:
        start_time = values.data.get("start_time")
        if start_time and end_time <= start_time:
            raise ValueError("end_time must be after start_time")
        return end_time

    @field_validator("origin", "destination")
    @classmethod
    def validate_coords(cls, value: tuple[float, float]) -> tuple[float, float]:
        lon, lat = value
        if not (-180.0 <= lon <= 180.0):
            raise ValueError("longitude must be between -180 and 180")
        if not (-90.0 <= lat <= 90.0):
            raise ValueError("latitude must be between -90 and 90")
        return value

    @model_validator(mode="after")
    def validate_profile_ranges(self) -> "DemandCreate":
        if not self.profile:
            raise ValueError("profile must not be empty")
        sorted_profile = sorted(self.profile, key=lambda item: item.from_time)
        for item in sorted_profile:
            if item.from_time < self.start_time or item.to_time > self.end_time:
                raise ValueError("profile ranges must be within start_time/end_time")
        return self


class PatchType(str, Enum):
    MODIFY_EDGE = "MODIFY_EDGE"
    ADD_EDGE = "ADD_EDGE"


class ScenarioCreate(BaseModel):
    name: str = Field(min_length=1)


class ScenarioPatchCreate(BaseModel):
    patch_type: PatchType
    edge_id: str | None = None
    changes: dict = Field(default_factory=dict)
    from_coord: tuple[float, float] | None = None
    to_coord: tuple[float, float] | None = None
    attributes: dict = Field(default_factory=dict)


class RunCreate(BaseModel):
    demand_id: str
    scenario_id: str | None = None


class RunStatus(str, Enum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class RunStatusResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    run_id: str
    status: RunStatus
    progress: float = 0.0
    message: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class RunBinsResponse(BaseModel):
    run_id: str
    min_time_bin: int | None = None
    max_time_bin: int | None = None
    count_bins: int = 0


class GeoJSONFeature(BaseModel):
    type: Literal["Feature"] = "Feature"
    geometry: dict
    properties: dict


class GeoJSONFeatureCollection(BaseModel):
    type: Literal["FeatureCollection"] = "FeatureCollection"
    features: list[GeoJSONFeature]


class NetworkImportRequest(BaseModel):
    osm_file: str | None = None
    bbox: tuple[float, float, float, float] | None = None  # min_lon, min_lat, max_lon, max_lat
    clear_existing: bool = True

    @model_validator(mode="after")
    def validate_source(self) -> "NetworkImportRequest":
        if not self.osm_file and not self.bbox:
            raise ValueError("either osm_file or bbox must be provided")
        if self.bbox:
            min_lon, min_lat, max_lon, max_lat = self.bbox
            if min_lon >= max_lon or min_lat >= max_lat:
                raise ValueError("invalid bbox ordering")
        return self


class GeocodeSuggestion(BaseModel):
    label: str
    lon: float
    lat: float


class GeocodeAutocompleteResponse(BaseModel):
    query: str
    suggestions: list[GeocodeSuggestion]
