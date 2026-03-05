from sim.engine import DemandBin, Edge, simulate


def test_queue_builds_under_low_capacity() -> None:
    edges = [
        Edge(
            edge_id="e1", source="A", target="B", length_km=1.0, speed_kph=60.0, capacity_vph=60.0
        ),
    ]
    demands = [[DemandBin(origin="A", destination="B", veh=20.0)] for _ in range(3)]

    results = simulate(edges, demands, bin_minutes=5)

    assert results["e1"][0]["queue_veh"] > 0
    assert results["e1"][2]["queue_veh"] > results["e1"][0]["queue_veh"]


def test_higher_capacity_reduces_queue_and_delay() -> None:
    low_cap = [
        Edge(
            edge_id="e1", source="A", target="B", length_km=1.0, speed_kph=60.0, capacity_vph=120.0
        ),
    ]
    high_cap = [
        Edge(
            edge_id="e1", source="A", target="B", length_km=1.0, speed_kph=60.0, capacity_vph=600.0
        ),
    ]
    demands = [[DemandBin(origin="A", destination="B", veh=40.0)] for _ in range(2)]

    low = simulate(low_cap, demands, bin_minutes=5)
    high = simulate(high_cap, demands, bin_minutes=5)

    assert high["e1"][1]["queue_veh"] < low["e1"][1]["queue_veh"]
    assert high["e1"][1]["delay_s"] < low["e1"][1]["delay_s"]


def test_dynamic_rerouting_avoids_congested_path() -> None:
    edges = [
        Edge(
            edge_id="ab", source="A", target="B", length_km=1.0, speed_kph=60.0, capacity_vph=600.0
        ),
        Edge(
            edge_id="bd", source="B", target="D", length_km=1.0, speed_kph=60.0, capacity_vph=600.0
        ),
        Edge(
            edge_id="ac", source="A", target="C", length_km=1.5, speed_kph=60.0, capacity_vph=600.0
        ),
        Edge(
            edge_id="cd", source="C", target="D", length_km=1.5, speed_kph=60.0, capacity_vph=600.0
        ),
    ]
    demands = [[DemandBin(origin="A", destination="D", veh=15.0)]]

    results = simulate(edges, demands, bin_minutes=5, initial_queue={"ab": 80.0, "bd": 80.0})

    # Demand should prefer A-C-D due to congestion on A-B-D.
    assert results["ac"][0]["flow_vph"] > 0
    assert results["cd"][0]["flow_vph"] > 0
    assert results["ab"][0]["flow_vph"] == 0
    assert results["bd"][0]["flow_vph"] == 0
