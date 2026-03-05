from __future__ import annotations

import os
from datetime import datetime, timezone
from math import asin, cos, radians, sin, sqrt

from celery import Celery
from geoalchemy2.elements import WKTElement
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from api.app.db import SessionLocal
from api.app.models import Demand, EdgeResult, Run, ScenarioPatch
from api.app.models import Edge as DbEdge
from api.app.repository import ensure_seed_edges, load_node_points, load_sim_edges
from api.app.schemas import RunStatus
from sim.engine import DemandBin, Edge, simulate

celery_app = Celery(
    "roadflow-worker",
    broker=os.getenv("CELERY_BROKER_URL", "redis://localhost:6379/0"),
    backend=os.getenv("CELERY_RESULT_BACKEND", "redis://localhost:6379/1"),
)

def _line_to_wkt(geom: dict) -> str:
    coords = geom.get("coordinates", [])
    points = ", ".join(f"{lon} {lat}" for lon, lat in coords)
    return f"LINESTRING({points})"


def _geometry_value(session: Session, geom: dict) -> dict | WKTElement:
    if session.bind and session.bind.dialect.name == "postgresql":
        return WKTElement(_line_to_wkt(geom), srid=4326)
    return geom


def _to_float(value: object, field_name: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid {field_name}: {value}") from exc


def _coord_tuple(value: object, field_name: str) -> tuple[float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError(f"invalid {field_name}: expected [lon, lat]")
    return (_to_float(value[0], f"{field_name}[0]"), _to_float(value[1], f"{field_name}[1]"))


def _upsert_edge_geometry(
    session: Session,
    edge_id: str,
    from_coord: tuple[float, float],
    to_coord: tuple[float, float],
) -> None:
    existing = session.get(DbEdge, edge_id)
    geom = {"type": "LineString", "coordinates": [list(from_coord), list(to_coord)]}
    if existing:
        existing.geom = _geometry_value(session, geom)
    else:
        session.add(
            DbEdge(
                edge_id=edge_id,
                source="",
                target="",
                length_km=1.0,
                speed_kph=30.0,
                capacity_vph=900.0,
                lanes=1,
                highway="residential",
                geom=_geometry_value(session, geom),
            )
        )


def _apply_scenario_patches(session: Session, scenario_id: str | None) -> list[Edge]:
    by_edge_id = {edge.edge_id: edge for edge in load_sim_edges(session)}
    if not scenario_id:
        return list(by_edge_id.values())

    patches = session.scalars(
        select(ScenarioPatch)
        .where(ScenarioPatch.scenario_id == scenario_id)
        .order_by(ScenarioPatch.id)
    ).all()

    for patch in patches:
        payload = patch.payload or {}
        patch_type = payload.get("patch_type")
        if patch_type == "MODIFY_EDGE":
            edge_id = payload.get("edge_id")
            edge = by_edge_id.get(edge_id)
            if not edge:
                raise ValueError(f"unknown edge_id in MODIFY_EDGE: {edge_id}")
            changes = payload.get("changes") or {}
            by_edge_id[edge_id] = Edge(
                edge_id=edge.edge_id,
                source=str(changes.get("source", edge.source)),
                target=str(changes.get("target", edge.target)),
                length_km=_to_float(changes.get("length_km", edge.length_km), "length_km"),
                speed_kph=_to_float(changes.get("speed_kph", edge.speed_kph), "speed_kph"),
                capacity_vph=_to_float(
                    changes.get("capacity_vph", edge.capacity_vph), "capacity_vph"
                ),
            )
        elif patch_type == "ADD_EDGE":
            attributes = payload.get("attributes") or {}
            edge_id = str(attributes.get("edge_id") or f"scenario_{scenario_id}_{patch.id}")
            source = str(attributes.get("source", ""))
            target = str(attributes.get("target", ""))
            if not source or not target:
                raise ValueError("ADD_EDGE requires attributes.source and attributes.target")
            length_km = _to_float(attributes.get("length_km", 1.0), "length_km")
            speed_kph = _to_float(attributes.get("speed_kph", 50.0), "speed_kph")
            capacity_vph = _to_float(attributes.get("capacity_vph", 900.0), "capacity_vph")
            from_coord = _coord_tuple(payload.get("from_coord") or [2.35, 48.85], "from_coord")
            to_coord = _coord_tuple(payload.get("to_coord") or [2.36, 48.86], "to_coord")
            _upsert_edge_geometry(session, edge_id, from_coord, to_coord)
            db_edge = session.get(DbEdge, edge_id)
            if db_edge:
                db_edge.source = source
                db_edge.target = target
                db_edge.length_km = length_km
                db_edge.speed_kph = speed_kph
                db_edge.capacity_vph = capacity_vph
                db_edge.lanes = int(_to_float(attributes.get("lanes", 1), "lanes"))
                db_edge.highway = str(attributes.get("highway", "residential"))
            by_edge_id[edge_id] = Edge(
                edge_id=edge_id,
                source=source,
                target=target,
                length_km=length_km,
                speed_kph=speed_kph,
                capacity_vph=capacity_vph,
            )

    return list(by_edge_id.values())


def _parse_iso_datetime(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _distance_km(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    r_km = 6371.0
    dlon = radians(lon2 - lon1)
    dlat = radians(lat2 - lat1)
    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
    return 2 * r_km * asin(sqrt(a))


def _nearest_node_id(
    points: list[tuple[str, float, float]],
    lon: float,
    lat: float,
) -> str:
    if not points:
        raise ValueError("no nodes available in graph")
    best_id = points[0][0]
    best_distance = float("inf")
    for node_id, node_lon, node_lat in points:
        current_distance = _distance_km(lon, lat, node_lon, node_lat)
        if current_distance < best_distance:
            best_id = node_id
            best_distance = current_distance
    return best_id


def _build_demands_by_bin(
    payload: dict,
    node_points: list[tuple[str, float, float]],
) -> tuple[list[list[DemandBin]], int]:
    start_time = _parse_iso_datetime(payload["start_time"])
    end_time = _parse_iso_datetime(payload["end_time"])
    bin_minutes = int(payload.get("bin_minutes", 5))
    if bin_minutes <= 0:
        raise ValueError("bin_minutes must be > 0")
    if end_time <= start_time:
        raise ValueError("end_time must be after start_time")

    profile = payload.get("profile", [])
    bin_seconds = bin_minutes * 60
    total_seconds = int((end_time - start_time).total_seconds())
    num_bins = max(1, (total_seconds + bin_seconds - 1) // bin_seconds)
    origin = payload.get("origin")
    destination = payload.get("destination")
    if not isinstance(origin, list) or len(origin) != 2:
        raise ValueError("demand.origin must be [lon, lat]")
    if not isinstance(destination, list) or len(destination) != 2:
        raise ValueError("demand.destination must be [lon, lat]")
    origin_node = _nearest_node_id(node_points, float(origin[0]), float(origin[1]))
    destination_node = _nearest_node_id(node_points, float(destination[0]), float(destination[1]))

    demands_by_bin: list[list[DemandBin]] = []
    for i in range(num_bins):
        bin_start = start_time.timestamp() + (i * bin_seconds)
        bin_end = bin_start + bin_seconds
        demand_bin: list[DemandBin] = []
        for profile_item in profile:
            from_time = _parse_iso_datetime(profile_item["from_time"]).timestamp()
            to_time = _parse_iso_datetime(profile_item["to_time"]).timestamp()
            if to_time <= bin_start or from_time >= bin_end:
                continue
            veh = float(profile_item["veh_per_hour"]) * (bin_minutes / 60.0)
            if veh <= 0:
                continue
            demand_bin.append(DemandBin(origin=origin_node, destination=destination_node, veh=veh))
        demands_by_bin.append(demand_bin)
    return demands_by_bin, bin_minutes


@celery_app.task(name="run_simulation")
def run_simulation_task(run_id: str) -> None:
    with SessionLocal() as session:
        run = session.get(Run, run_id)
        if not run:
            return

        run.status = RunStatus.RUNNING.value
        run.progress = 0.1
        run.started_at = datetime.now(timezone.utc)
        run.finished_at = None
        run.message = "Running simulation"
        session.commit()

        try:
            demand = session.get(Demand, run.demand_id)
            if not demand:
                raise ValueError(f"demand not found: {run.demand_id}")

            ensure_seed_edges(session)
            node_points = load_node_points(session)
            simulation_edges = _apply_scenario_patches(session, run.scenario_id)
            demands_by_bin, bin_minutes = _build_demands_by_bin(demand.payload, node_points)

            session.execute(delete(EdgeResult).where(EdgeResult.run_id == run_id))
            session.commit()

            simulation_result = simulate(
                edges=simulation_edges,
                demands_by_bin=demands_by_bin,
                bin_minutes=bin_minutes,
            )

            for edge_id, bins in simulation_result.items():
                for time_bin, metrics in enumerate(bins):
                    session.add(
                        EdgeResult(
                            run_id=run_id,
                            edge_id=edge_id,
                            time_bin=time_bin,
                            flow_vph=metrics["flow_vph"],
                            queue_veh=metrics["queue_veh"],
                            delay_s=metrics["delay_s"],
                            v_over_c=metrics["v_over_c"],
                            speed_kph=metrics["speed_kph"],
                        )
                    )

            run.progress = 0.95
            run.message = "Persisting simulation results"
            session.commit()

            run.progress = 1.0
            run.status = RunStatus.COMPLETED.value
            run.message = "Completed"
            run.finished_at = datetime.now(timezone.utc)
            session.commit()
        except Exception as exc:
            session.rollback()
            failed_run = session.get(Run, run_id)
            if not failed_run:
                return
            failed_run.status = RunStatus.FAILED.value
            failed_run.progress = 1.0
            failed_run.message = f"Failed: {exc}"
            failed_run.finished_at = datetime.now(timezone.utc)
            session.commit()
