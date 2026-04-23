from __future__ import annotations

import json
from datetime import datetime, timezone
from uuid import uuid4

from geoalchemy2.elements import WKTElement
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from api.app.models import Demand, Edge, EdgeResult, Node, Run, Scenario, ScenarioPatch
from api.app.schemas import RunStatus
from sim.engine import Edge as SimEdge

EDGE_SEED = {
    "e1": {
        "source": "1001",
        "target": "1002",
        "length_km": 1.0,
        "speed_kph": 50.0,
        "capacity_vph": 900.0,
        "lanes": 1,
        "highway": "residential",
        "geom": {"type": "LineString", "coordinates": [[2.35, 48.85], [2.355, 48.855]]},
    },
    "e2": {
        "source": "1002",
        "target": "1003",
        "length_km": 1.2,
        "speed_kph": 50.0,
        "capacity_vph": 900.0,
        "lanes": 1,
        "highway": "residential",
        "geom": {"type": "LineString", "coordinates": [[2.355, 48.855], [2.36, 48.86]]},
    },
}
NODE_SEED = [
    (1001, (2.35, 48.85)),
    (1002, (2.355, 48.855)),
    (1003, (2.36, 48.86)),
]


def _line_to_wkt(geom: dict) -> str:
    coords = geom.get("coordinates", [])
    points = ", ".join(f"{lon} {lat}" for lon, lat in coords)
    return f"LINESTRING({points})"


def _geometry_value(session: Session, geom: dict) -> dict | WKTElement:
    if session.bind and session.bind.dialect.name == "postgresql":
        return WKTElement(_line_to_wkt(geom), srid=4326)
    return geom


def _row_geometry(session: Session, edge_geom: dict, edge_id: str) -> dict:
    if session.bind and session.bind.dialect.name == "postgresql":
        geojson = session.scalar(
            select(func.ST_AsGeoJSON(Edge.geom)).where(Edge.edge_id == edge_id)
        )
        return json.loads(geojson) if geojson else {"type": "LineString", "coordinates": []}
    return edge_geom


def _point_to_wkt(lon: float, lat: float) -> str:
    return f"POINT({lon} {lat})"


def _point_geometry_value(session: Session, lon: float, lat: float) -> dict | WKTElement:
    if session.bind and session.bind.dialect.name == "postgresql":
        return WKTElement(_point_to_wkt(lon, lat), srid=4326)
    return {"type": "Point", "coordinates": [lon, lat]}


def create_demand(session: Session, payload: dict) -> str:
    demand_id = str(uuid4())
    session.add(
        Demand(
            demand_id=demand_id,
            payload=payload,
            created_at=datetime.now(timezone.utc),
        )
    )
    session.commit()
    return demand_id


def create_scenario(session: Session, name: str) -> str:
    scenario_id = str(uuid4())
    session.add(Scenario(scenario_id=scenario_id, name=name, created_at=datetime.now(timezone.utc)))
    session.commit()
    return scenario_id


def scenario_exists(session: Session, scenario_id: str) -> bool:
    return session.get(Scenario, scenario_id) is not None


def demand_exists(session: Session, demand_id: str) -> bool:
    return session.get(Demand, demand_id) is not None


def add_patch(session: Session, scenario_id: str, payload: dict) -> None:
    session.add(
        ScenarioPatch(
            scenario_id=scenario_id,
            payload=payload,
            created_at=datetime.now(timezone.utc),
        )
    )
    session.commit()


def ensure_seed_edges(session: Session) -> None:
    if not session.scalar(select(Node.id).limit(1)):
        for osm_id, (lon, lat) in NODE_SEED:
            session.add(Node(osm_id=osm_id, geom=_point_geometry_value(session, lon, lat)))
        session.commit()
    if session.scalar(select(Edge.edge_id).limit(1)):
        return
    for edge_id, payload in EDGE_SEED.items():
        session.add(
            Edge(
                edge_id=edge_id,
                source=payload["source"],
                target=payload["target"],
                length_km=payload["length_km"],
                speed_kph=payload["speed_kph"],
                capacity_vph=payload["capacity_vph"],
                lanes=payload["lanes"],
                highway=payload["highway"],
                geom=_geometry_value(session, payload["geom"]),
            )
        )
    session.commit()


def load_sim_edges(session: Session) -> list[SimEdge]:
    rows = session.scalars(select(Edge)).all()
    return [
        SimEdge(
            edge_id=row.edge_id,
            source=row.source,
            target=row.target,
            length_km=row.length_km,
            speed_kph=row.speed_kph,
            capacity_vph=row.capacity_vph,
        )
        for row in rows
    ]


def load_node_points(session: Session) -> list[tuple[str, float, float]]:
    if session.bind and session.bind.dialect.name == "postgresql":
        rows = session.execute(
            select(
                Node.id,
                Node.osm_id,
                func.ST_X(Node.geom).label("lon"),
                func.ST_Y(Node.geom).label("lat"),
            )
        ).all()
        return [
            (
                str(row.osm_id) if row.osm_id is not None else str(row.id),
                float(row.lon),
                float(row.lat),
            )
            for row in rows
        ]

    rows = session.scalars(select(Node)).all()
    points: list[tuple[str, float, float]] = []
    for row in rows:
        coords = row.geom.get("coordinates", []) if isinstance(row.geom, dict) else []
        if len(coords) == 2:
            node_id = str(row.osm_id) if row.osm_id is not None else str(row.id)
            points.append((node_id, float(coords[0]), float(coords[1])))
    return points


def create_run(session: Session, demand_id: str, scenario_id: str | None) -> Run:
    run = Run(
        run_id=str(uuid4()),
        demand_id=demand_id,
        scenario_id=scenario_id,
        status=RunStatus.QUEUED.value,
        progress=0.0,
        message="Queued",
        created_at=datetime.now(timezone.utc),
    )
    session.add(run)
    session.commit()
    session.refresh(run)
    return run


def get_run(session: Session, run_id: str) -> Run | None:
    return session.get(Run, run_id)


def get_run_time_bin_bounds(session: Session, run_id: str) -> tuple[int | None, int | None, int]:
    min_bin, max_bin, count_rows = session.execute(
        select(
            func.min(EdgeResult.time_bin),
            func.max(EdgeResult.time_bin),
            func.count(func.distinct(EdgeResult.time_bin)),
        ).where(EdgeResult.run_id == run_id)
    ).one()
    return (
        int(min_bin) if min_bin is not None else None,
        int(max_bin) if max_bin is not None else None,
        int(count_rows or 0),
    )


def get_edge_features(session: Session, run_id: str, time_bin: int) -> list[dict]:
    rows = session.execute(
        select(Edge, EdgeResult).join(
            EdgeResult,
            and_(
                Edge.edge_id == EdgeResult.edge_id,
                EdgeResult.run_id == run_id,
                EdgeResult.time_bin == time_bin,
            ),
        )
    ).all()

    features = []
    for edge, result in rows:
        features.append(
            {
                "geometry": _row_geometry(session, edge.geom, edge.edge_id),
                "properties": {
                    "edge_id": edge.edge_id,
                    "source": edge.source,
                    "target": edge.target,
                    "flow_vph": result.flow_vph,
                    "queue_veh": result.queue_veh,
                    "delay_s": result.delay_s,
                    "v_over_c": result.v_over_c,
                    "speed_kph": result.speed_kph,
                },
            }
        )
    return features


def get_diff_features(
    session: Session, run_before: str, run_after: str, time_bin: int
) -> list[dict]:
    before_rows = session.execute(
        select(
            EdgeResult.edge_id, EdgeResult.flow_vph, EdgeResult.queue_veh, EdgeResult.delay_s
        ).where(
            EdgeResult.run_id == run_before,
            EdgeResult.time_bin == time_bin,
        )
    ).all()
    after_rows = session.execute(
        select(
            EdgeResult.edge_id, EdgeResult.flow_vph, EdgeResult.queue_veh, EdgeResult.delay_s
        ).where(
            EdgeResult.run_id == run_after,
            EdgeResult.time_bin == time_bin,
        )
    ).all()

    before_map = {row.edge_id: row for row in before_rows}
    after_map = {row.edge_id: row for row in after_rows}
    edge_ids = before_map.keys() & after_map.keys()

    features = []
    for edge_id in edge_ids:
        edge = session.get(Edge, edge_id)
        if not edge:
            continue
        b = before_map[edge_id]
        a = after_map[edge_id]
        features.append(
            {
                "geometry": _row_geometry(session, edge.geom, edge.edge_id),
                "properties": {
                    "edge_id": edge_id,
                    "source": edge.source,
                    "target": edge.target,
                    "delta_flow_vph": a.flow_vph - b.flow_vph,
                    "delta_queue_veh": a.queue_veh - b.queue_veh,
                    "delta_delay_s": a.delay_s - b.delay_s,
                },
            }
        )
    return features
