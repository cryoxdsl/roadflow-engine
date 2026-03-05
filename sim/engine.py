from __future__ import annotations

from dataclasses import dataclass
from math import inf


@dataclass(frozen=True)
class Edge:
    edge_id: str
    source: str
    target: str
    length_km: float
    speed_kph: float
    capacity_vph: float


@dataclass(frozen=True)
class DemandBin:
    origin: str
    destination: str
    veh: float


def _dijkstra(
    adjacency: dict[str, list[Edge]],
    costs: dict[str, float],
    origin: str,
    destination: str,
) -> list[str]:
    dist: dict[str, float] = {origin: 0.0}
    prev_edge: dict[str, str] = {}
    prev_node: dict[str, str] = {}
    visited: set[str] = set()

    while True:
        current = None
        current_dist = inf
        for node, value in dist.items():
            if node in visited:
                continue
            if value < current_dist:
                current = node
                current_dist = value
        if current is None or current == destination:
            break
        visited.add(current)
        for edge in adjacency.get(current, []):
            nxt = edge.target
            trial = current_dist + costs[edge.edge_id]
            if trial < dist.get(nxt, inf):
                dist[nxt] = trial
                prev_edge[nxt] = edge.edge_id
                prev_node[nxt] = current

    if destination not in dist:
        return []

    path: list[str] = []
    cursor = destination
    while cursor != origin:
        edge_id = prev_edge[cursor]
        path.append(edge_id)
        cursor = prev_node[cursor]
    path.reverse()
    return path


def simulate(
    edges: list[Edge],
    demands_by_bin: list[list[DemandBin]],
    bin_minutes: int = 5,
    initial_queue: dict[str, float] | None = None,
) -> dict[str, list[dict[str, float]]]:
    adjacency: dict[str, list[Edge]] = {}
    for edge in edges:
        adjacency.setdefault(edge.source, []).append(edge)

    queue = {edge.edge_id: 0.0 for edge in edges}
    if initial_queue:
        queue.update(initial_queue)

    results = {edge.edge_id: [] for edge in edges}
    bin_seconds = float(bin_minutes * 60)

    for demand_bin in demands_by_bin:
        costs = {}
        for edge in edges:
            free_flow_s = (edge.length_km / max(edge.speed_kph, 1.0)) * 3600.0
            cap_bin = max(edge.capacity_vph * (bin_minutes / 60.0), 1.0)
            congestion_penalty_s = (queue[edge.edge_id] / cap_bin) * bin_seconds
            costs[edge.edge_id] = free_flow_s + congestion_penalty_s

        inflow = {edge.edge_id: 0.0 for edge in edges}
        for od in demand_bin:
            path = _dijkstra(adjacency, costs, od.origin, od.destination)
            for edge_id in path:
                inflow[edge_id] += od.veh

        for edge in edges:
            cap_bin = edge.capacity_vph * (bin_minutes / 60.0)
            total = queue[edge.edge_id] + inflow[edge.edge_id]
            outflow = min(total, cap_bin)
            queue_next = max(total - outflow, 0.0)
            delay_s = (queue_next / max(cap_bin, 0.001)) * bin_seconds
            v_over_c = (inflow[edge.edge_id] / cap_bin) if cap_bin > 0 else 0.0

            results[edge.edge_id].append(
                {
                    "flow_vph": inflow[edge.edge_id] * (60.0 / bin_minutes),
                    "queue_veh": queue_next,
                    "delay_s": delay_s,
                    "v_over_c": v_over_c,
                    "speed_kph": edge.speed_kph,
                }
            )
            queue[edge.edge_id] = queue_next

    return results
