from __future__ import annotations

import os
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session

from api.app.db import get_session, init_db
from api.app.geocoding import fetch_photon_suggestions
from api.app.osm_import import import_osm_bbox, import_osm_xml
from api.app.repository import (
    add_patch,
    create_demand,
    create_run,
    create_scenario,
    demand_exists,
    get_diff_features,
    get_edge_features,
    get_run,
    get_run_time_bin_bounds,
    scenario_exists,
)
from api.app.schemas import (
    DemandCreate,
    GeocodeAutocompleteResponse,
    GeocodeSuggestion,
    GeoJSONFeature,
    GeoJSONFeatureCollection,
    NetworkImportRequest,
    RunBinsResponse,
    RunCreate,
    RunStatusResponse,
    ScenarioCreate,
    ScenarioPatchCreate,
)
from worker.app.tasks import run_simulation_task


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(title="Roadflow Engine API", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/geocode/autocomplete", response_model=GeocodeAutocompleteResponse)
def geocode_autocomplete(
    q: str = Query(min_length=2, max_length=256),
    limit: int = Query(default=5, ge=1, le=10),
) -> GeocodeAutocompleteResponse:
    try:
        suggestions = fetch_photon_suggestions(q, limit)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"geocoding service failed: {exc}") from exc
    return GeocodeAutocompleteResponse(
        query=q,
        suggestions=[GeocodeSuggestion(**item) for item in suggestions],
    )


@app.post("/demands")
def create_demand_endpoint(
    payload: DemandCreate, session: Session = Depends(get_session)
) -> dict[str, str]:
    demand_id = create_demand(session, payload.model_dump(mode="json"))
    return {"demand_id": demand_id}


@app.post("/networks/import")
def import_network_endpoint(
    payload: NetworkImportRequest, session: Session = Depends(get_session)
) -> dict[str, int | str]:
    try:
        if payload.osm_file:
            nodes_count, edges_count = import_osm_xml(
                session=session,
                path=payload.osm_file,
                clear_existing=payload.clear_existing,
            )
            return {
                "source": "osm_file",
                "nodes_count": nodes_count,
                "edges_count": edges_count,
            }

        assert payload.bbox is not None
        min_lon, min_lat, max_lon, max_lat = payload.bbox
        nodes_count, edges_count = import_osm_bbox(
            session=session,
            min_lon=min_lon,
            min_lat=min_lat,
            max_lon=max_lon,
            max_lat=max_lat,
            clear_existing=payload.clear_existing,
        )
        return {
            "source": "bbox",
            "nodes_count": nodes_count,
            "edges_count": edges_count,
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/scenarios")
def create_scenario_endpoint(
    payload: ScenarioCreate, session: Session = Depends(get_session)
) -> dict[str, str]:
    scenario_id = create_scenario(session, payload.name)
    return {"scenario_id": scenario_id}


@app.post("/scenarios/{scenario_id}/patches")
def create_scenario_patch(
    scenario_id: str,
    payload: ScenarioPatchCreate,
    session: Session = Depends(get_session),
) -> dict[str, str]:
    if not scenario_exists(session, scenario_id):
        raise HTTPException(status_code=404, detail="scenario not found")
    if payload.patch_type.value == "MODIFY_EDGE" and not payload.edge_id:
        raise HTTPException(status_code=422, detail="edge_id required for MODIFY_EDGE")
    if payload.patch_type.value == "ADD_EDGE" and (not payload.from_coord or not payload.to_coord):
        raise HTTPException(status_code=422, detail="coords required for ADD_EDGE")

    add_patch(session, scenario_id, payload.model_dump(mode="json"))
    return {"status": "ok"}


@app.post("/runs", response_model=RunStatusResponse)
def create_run_endpoint(
    payload: RunCreate, session: Session = Depends(get_session)
) -> RunStatusResponse:
    if not demand_exists(session, payload.demand_id):
        raise HTTPException(status_code=404, detail="demand not found")
    if payload.scenario_id and not scenario_exists(session, payload.scenario_id):
        raise HTTPException(status_code=404, detail="scenario not found")

    run = create_run(session, payload.demand_id, payload.scenario_id)
    if os.getenv("ROADFLOW_ENQUEUE", "1") == "1":
        try:
            run_simulation_task.delay(run.run_id)
        except Exception as exc:
            run.message = f"Queued (enqueue failed: {exc})"
            session.commit()
    return RunStatusResponse.model_validate(run, from_attributes=True)


@app.get("/runs/{run_id}", response_model=RunStatusResponse)
def get_run_endpoint(run_id: str, session: Session = Depends(get_session)) -> RunStatusResponse:
    run = get_run(session, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="run not found")
    return RunStatusResponse.model_validate(run, from_attributes=True)


@app.get("/runs/{run_id}/bins", response_model=RunBinsResponse)
def get_run_bins(run_id: str, session: Session = Depends(get_session)) -> RunBinsResponse:
    run = get_run(session, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="run not found")
    min_bin, max_bin, count_bins = get_run_time_bin_bounds(session, run_id)
    return RunBinsResponse(
        run_id=run_id,
        min_time_bin=min_bin,
        max_time_bin=max_bin,
        count_bins=count_bins,
    )


@app.get("/runs/{run_id}/edges", response_model=GeoJSONFeatureCollection)
def get_run_edges(
    run_id: str,
    time_bin: int = Query(ge=0),
    session: Session = Depends(get_session),
) -> GeoJSONFeatureCollection:
    if not get_run(session, run_id):
        raise HTTPException(status_code=404, detail="run not found")

    features_data = get_edge_features(session, run_id, time_bin)
    features = [GeoJSONFeature(**item) for item in features_data]
    return GeoJSONFeatureCollection(features=features)


@app.get("/diff/edges", response_model=GeoJSONFeatureCollection)
def get_diff_edges(
    run_before: str,
    run_after: str,
    time_bin: int = Query(ge=0),
    session: Session = Depends(get_session),
) -> GeoJSONFeatureCollection:
    if not get_run(session, run_before):
        raise HTTPException(status_code=404, detail=f"run not found: {run_before}")
    if not get_run(session, run_after):
        raise HTTPException(status_code=404, detail=f"run not found: {run_after}")

    features_data = get_diff_features(session, run_before, run_after, time_bin)
    features = [GeoJSONFeature(**item) for item in features_data]
    return GeoJSONFeatureCollection(features=features)
