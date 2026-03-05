from __future__ import annotations

import argparse
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from math import asin, cos, radians, sin, sqrt
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from geoalchemy2.elements import WKTElement
from sqlalchemy import delete
from sqlalchemy.orm import Session

from api.app.db import SessionLocal, init_db
from api.app.models import Edge, EdgeResult, Node
from sim.defaults import CAPACITY_PER_LANE_VPH, edge_defaults

OVERPASS_ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.openstreetmap.ru/api/interpreter",
]


@dataclass(frozen=True)
class ParsedEdge:
    edge_id: str
    source: str
    target: str
    length_km: float
    speed_kph: float
    capacity_vph: float
    lanes: int
    highway: str
    geom: dict


def _distance_km(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    r_km = 6371.0
    dlon = radians(lon2 - lon1)
    dlat = radians(lat2 - lat1)
    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
    return 2 * r_km * asin(sqrt(a))


def _line_to_wkt(geom: dict) -> str:
    coords = geom.get("coordinates", [])
    points = ", ".join(f"{lon} {lat}" for lon, lat in coords)
    return f"LINESTRING({points})"


def _point_to_wkt(lon: float, lat: float) -> str:
    return f"POINT({lon} {lat})"


def _geometry_value(session: Session, geom: dict) -> dict | WKTElement:
    if session.bind and session.bind.dialect.name == "postgresql":
        return WKTElement(_line_to_wkt(geom), srid=4326)
    return geom


def _point_geometry_value(session: Session, lon: float, lat: float) -> dict | WKTElement:
    if session.bind and session.bind.dialect.name == "postgresql":
        return WKTElement(_point_to_wkt(lon, lat), srid=4326)
    return {"type": "Point", "coordinates": [lon, lat]}


def _parse_int(value: str | None) -> int | None:
    if not value:
        return None
    match = re.search(r"\d+", value)
    if not match:
        return None
    return int(match.group(0))


def _parse_float(value: str | None) -> float | None:
    if not value:
        return None
    match = re.search(r"\d+(\.\d+)?", value)
    if not match:
        return None
    return float(match.group(0))


def _build_edges(
    nodes: dict[str, tuple[float, float]],
    way_id: str,
    node_refs: list[str],
    highway: str,
    speed_kph: float,
    lanes: int,
    oneway: bool,
) -> list[ParsedEdge]:
    edges: list[ParsedEdge] = []
    capacity_vph = float(lanes * CAPACITY_PER_LANE_VPH)
    for idx in range(len(node_refs) - 1):
        source = node_refs[idx]
        target = node_refs[idx + 1]
        if source not in nodes or target not in nodes:
            continue
        source_lon, source_lat = nodes[source]
        target_lon, target_lat = nodes[target]
        length_km = _distance_km(source_lon, source_lat, target_lon, target_lat)
        geom = {
            "type": "LineString",
            "coordinates": [[source_lon, source_lat], [target_lon, target_lat]],
        }
        forward_id = f"{way_id}:{source}->{target}"
        edges.append(
            ParsedEdge(
                edge_id=forward_id,
                source=source,
                target=target,
                length_km=max(length_km, 0.01),
                speed_kph=speed_kph,
                capacity_vph=capacity_vph,
                lanes=lanes,
                highway=highway,
                geom=geom,
            )
        )
        if not oneway:
            backward_id = f"{way_id}:{target}->{source}"
            back_geom = {
                "type": "LineString",
                "coordinates": [[target_lon, target_lat], [source_lon, source_lat]],
            }
            edges.append(
                ParsedEdge(
                    edge_id=backward_id,
                    source=target,
                    target=source,
                    length_km=max(length_km, 0.01),
                    speed_kph=speed_kph,
                    capacity_vph=capacity_vph,
                    lanes=lanes,
                    highway=highway,
                    geom=back_geom,
                )
            )
    return edges


def parse_osm_xml(path: str) -> tuple[list[tuple[int, float, float]], list[ParsedEdge]]:
    root = ET.parse(path).getroot()
    return _parse_osm_root(root)


def parse_osm_xml_string(xml_text: str) -> tuple[list[tuple[int, float, float]], list[ParsedEdge]]:
    root = ET.fromstring(xml_text)
    return _parse_osm_root(root)


def _parse_osm_root(root: ET.Element) -> tuple[list[tuple[int, float, float]], list[ParsedEdge]]:
    nodes: dict[str, tuple[float, float]] = {}
    for node in root.findall("node"):
        node_id = node.get("id")
        lon = node.get("lon")
        lat = node.get("lat")
        if not node_id or lon is None or lat is None:
            continue
        nodes[node_id] = (float(lon), float(lat))

    parsed_edges: list[ParsedEdge] = []
    for way in root.findall("way"):
        tags = {tag.get("k"): tag.get("v") for tag in way.findall("tag")}
        highway = tags.get("highway")
        if not highway:
            continue
        default_speed, default_lanes, _ = edge_defaults(highway)
        speed_kph = _parse_float(tags.get("maxspeed")) or default_speed
        lanes = _parse_int(tags.get("lanes")) or default_lanes
        oneway = tags.get("oneway") in {"yes", "1", "true"}
        node_refs = [nd.get("ref") for nd in way.findall("nd") if nd.get("ref")]
        if len(node_refs) < 2:
            continue
        way_id = way.get("id") or "way"
        parsed_edges.extend(
            _build_edges(nodes, way_id, node_refs, highway, speed_kph, lanes, oneway)
        )

    parsed_nodes = [
        (int(node_id), lon, lat) for node_id, (lon, lat) in nodes.items() if node_id.isdigit()
    ]
    return parsed_nodes, parsed_edges


def import_osm_xml(session: Session, path: str, clear_existing: bool = True) -> tuple[int, int]:
    nodes, edges = parse_osm_xml(path)
    return _persist_graph(session, nodes, edges, clear_existing)


def _persist_graph(
    session: Session,
    nodes: list[tuple[int, float, float]],
    edges: list[ParsedEdge],
    clear_existing: bool,
) -> tuple[int, int]:
    if clear_existing:
        session.execute(delete(EdgeResult))
        session.execute(delete(Edge))
        session.execute(delete(Node))
        session.commit()

    for osm_id, lon, lat in nodes:
        session.add(Node(osm_id=osm_id, geom=_point_geometry_value(session, lon, lat)))

    for edge in edges:
        session.add(
            Edge(
                edge_id=edge.edge_id,
                source=edge.source,
                target=edge.target,
                length_km=edge.length_km,
                speed_kph=edge.speed_kph,
                capacity_vph=edge.capacity_vph,
                lanes=edge.lanes,
                highway=edge.highway,
                geom=_geometry_value(session, edge.geom),
            )
        )
    session.commit()
    return (len(nodes), len(edges))


def _overpass_query(min_lon: float, min_lat: float, max_lon: float, max_lat: float) -> str:
    return f"""
[out:xml][timeout:60];
(
  way["highway"]({min_lat},{min_lon},{max_lat},{max_lon});
);
(._;>;);
out body;
""".strip()


def download_osm_xml_bbox(
    min_lon: float,
    min_lat: float,
    max_lon: float,
    max_lat: float,
) -> str:
    query = _overpass_query(min_lon=min_lon, min_lat=min_lat, max_lon=max_lon, max_lat=max_lat)
    payload = urlencode({"data": query}).encode("utf-8")
    errors: list[str] = []
    for endpoint in OVERPASS_ENDPOINTS:
        for attempt in range(1, 3):
            request = Request(
                endpoint,
                data=payload,
                headers={"Content-Type": "application/x-www-form-urlencoded; charset=utf-8"},
            )
            try:
                with urlopen(request, timeout=90) as response:
                    body = response.read().decode("utf-8")
                if "<osm" not in body:
                    errors.append(
                        f"{endpoint} attempt {attempt}: unexpected response (missing <osm>)"
                    )
                else:
                    return body
            except URLError as exc:
                errors.append(f"{endpoint} attempt {attempt}: {exc}")
            if attempt == 1:
                time.sleep(0.4)
    raise ValueError("failed to download OSM data from Overpass; " + " | ".join(errors))


def import_osm_bbox(
    session: Session,
    min_lon: float,
    min_lat: float,
    max_lon: float,
    max_lat: float,
    clear_existing: bool = True,
) -> tuple[int, int]:
    if min_lon >= max_lon or min_lat >= max_lat:
        raise ValueError("invalid bbox ordering")
    xml_text = download_osm_xml_bbox(
        min_lon=min_lon,
        min_lat=min_lat,
        max_lon=max_lon,
        max_lat=max_lat,
    )
    nodes, edges = parse_osm_xml_string(xml_text)
    return _persist_graph(session, nodes, edges, clear_existing)


def main() -> None:
    parser = argparse.ArgumentParser(description="Import OSM XML into nodes/edges tables")
    parser.add_argument("--osm-file", help="Path to .osm XML file")
    parser.add_argument(
        "--bbox",
        nargs=4,
        type=float,
        metavar=("MIN_LON", "MIN_LAT", "MAX_LON", "MAX_LAT"),
    )
    parser.add_argument("--no-clear", action="store_true", help="Do not clear existing graph")
    args = parser.parse_args()

    if not args.osm_file and not args.bbox:
        raise SystemExit("provide --osm-file or --bbox")

    init_db()
    with SessionLocal() as session:
        if args.osm_file:
            osm_path = Path(args.osm_file)
            if not osm_path.exists():
                raise SystemExit(f"osm file not found: {osm_path}")
            nodes_count, edges_count = import_osm_xml(
                session=session,
                path=str(osm_path),
                clear_existing=not args.no_clear,
            )
            print(f"Imported {nodes_count} nodes and {edges_count} directed edges from {osm_path}")
        else:
            assert args.bbox is not None
            min_lon, min_lat, max_lon, max_lat = args.bbox
            nodes_count, edges_count = import_osm_bbox(
                session=session,
                min_lon=min_lon,
                min_lat=min_lat,
                max_lon=max_lon,
                max_lat=max_lat,
                clear_existing=not args.no_clear,
            )
            print(
                "Imported "
                f"{nodes_count} nodes and {edges_count} directed edges from bbox "
                f"({min_lon}, {min_lat}, {max_lon}, {max_lat})"
            )


if __name__ == "__main__":
    main()
