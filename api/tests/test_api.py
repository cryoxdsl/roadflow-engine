from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.app.db import reset_db
from api.app.main import app
from worker.app.tasks import run_simulation_task


@pytest.fixture(autouse=True)
def clean_db(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROADFLOW_ENQUEUE", "0")
    reset_db()


def _demand_payload() -> dict:
    now = datetime.now(timezone.utc)
    return {
        "origin": [2.35, 48.85],
        "destination": [2.36, 48.86],
        "start_time": now.isoformat(),
        "end_time": (now + timedelta(hours=1)).isoformat(),
        "bin_minutes": 5,
        "profile": [
            {
                "from_time": now.isoformat(),
                "to_time": (now + timedelta(minutes=30)).isoformat(),
                "veh_per_hour": 600,
            }
        ],
    }


def test_create_demand() -> None:
    client = TestClient(app)
    res = client.post("/demands", json=_demand_payload())
    assert res.status_code == 200
    assert "demand_id" in res.json()


def test_enqueue_run_and_get_status() -> None:
    client = TestClient(app)
    demand = client.post("/demands", json=_demand_payload()).json()

    run_res = client.post("/runs", json={"demand_id": demand["demand_id"], "scenario_id": None})
    assert run_res.status_code == 200
    run_id = run_res.json()["run_id"]

    status_res = client.get(f"/runs/{run_id}")
    assert status_res.status_code == 200
    assert status_res.json()["run_id"] == run_id


def test_fetch_geojson_results() -> None:
    client = TestClient(app)
    demand = client.post("/demands", json=_demand_payload()).json()
    run = client.post("/runs", json={"demand_id": demand["demand_id"], "scenario_id": None}).json()
    run_simulation_task(run["run_id"])

    edges = client.get(f"/runs/{run['run_id']}/edges", params={"time_bin": 0})
    assert edges.status_code == 200
    body = edges.json()
    assert body["type"] == "FeatureCollection"
    assert len(body["features"]) >= 1
    first_props = body["features"][0]["properties"]
    assert "flow_vph" in first_props


def test_get_run_bins() -> None:
    client = TestClient(app)
    demand = client.post("/demands", json=_demand_payload()).json()
    run = client.post("/runs", json={"demand_id": demand["demand_id"], "scenario_id": None}).json()
    run_simulation_task(run["run_id"])

    bins_res = client.get(f"/runs/{run['run_id']}/bins")
    assert bins_res.status_code == 200
    bins = bins_res.json()
    assert bins["run_id"] == run["run_id"]
    assert bins["min_time_bin"] == 0
    assert bins["max_time_bin"] >= 0
    assert bins["count_bins"] >= 1


def _features_by_edge_id(client: TestClient, run_id: str, time_bin: int = 0) -> dict[str, dict]:
    edges = client.get(f"/runs/{run_id}/edges", params={"time_bin": time_bin})
    assert edges.status_code == 200
    body = edges.json()
    return {feature["properties"]["edge_id"]: feature["properties"] for feature in body["features"]}


def test_scenario_modify_edge_changes_capacity_metrics() -> None:
    client = TestClient(app)
    demand = client.post("/demands", json=_demand_payload()).json()

    baseline_run = client.post(
        "/runs", json={"demand_id": demand["demand_id"], "scenario_id": None}
    ).json()
    run_simulation_task(baseline_run["run_id"])
    baseline = _features_by_edge_id(client, baseline_run["run_id"])

    scenario = client.post("/scenarios", json={"name": "low-capacity"}).json()
    patch_res = client.post(
        f"/scenarios/{scenario['scenario_id']}/patches",
        json={
            "patch_type": "MODIFY_EDGE",
            "edge_id": "e1",
            "changes": {"capacity_vph": 300},
        },
    )
    assert patch_res.status_code == 200

    scenario_run = client.post(
        "/runs",
        json={"demand_id": demand["demand_id"], "scenario_id": scenario["scenario_id"]},
    ).json()
    run_simulation_task(scenario_run["run_id"])
    scenario_features = _features_by_edge_id(client, scenario_run["run_id"])

    assert scenario_features["e1"]["v_over_c"] > baseline["e1"]["v_over_c"]


def test_scenario_add_edge_is_used_by_routing() -> None:
    client = TestClient(app)
    demand = client.post("/demands", json=_demand_payload()).json()
    scenario = client.post("/scenarios", json={"name": "shortcut"}).json()

    patch_res = client.post(
        f"/scenarios/{scenario['scenario_id']}/patches",
        json={
            "patch_type": "ADD_EDGE",
            "from_coord": [2.35, 48.85],
            "to_coord": [2.36, 48.86],
            "attributes": {
                "edge_id": "e3",
                "source": "1001",
                "target": "1003",
                "length_km": 0.5,
                "speed_kph": 50,
                "capacity_vph": 900,
            },
        },
    )
    assert patch_res.status_code == 200

    run = client.post(
        "/runs",
        json={"demand_id": demand["demand_id"], "scenario_id": scenario["scenario_id"]},
    ).json()
    run_simulation_task(run["run_id"])
    features = _features_by_edge_id(client, run["run_id"])

    assert "e3" in features
    assert features["e3"]["flow_vph"] > 0


def test_import_network_from_osm_file() -> None:
    client = TestClient(app)
    osm_file = Path("api/tests/.tmp_network_import.osm")
    osm_file.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<osm version="0.6">
  <node id="1001" lat="48.8500" lon="2.3500" />
  <node id="1002" lat="48.8550" lon="2.3550" />
  <way id="42">
    <nd ref="1001" />
    <nd ref="1002" />
    <tag k="highway" v="residential" />
  </way>
</osm>
""",
        encoding="utf-8",
    )
    try:
        res = client.post("/networks/import", json={"osm_file": str(osm_file)})
        assert res.status_code == 200
        body = res.json()
        assert body["source"] == "osm_file"
        assert body["nodes_count"] == 2
        assert body["edges_count"] == 2
    finally:
        try:
            osm_file.unlink()
        except FileNotFoundError:
            pass


def test_import_network_requires_file_or_bbox() -> None:
    client = TestClient(app)
    res = client.post("/networks/import", json={})
    assert res.status_code == 422


def test_demand_rejects_invalid_coordinates() -> None:
    client = TestClient(app)
    payload = _demand_payload()
    payload["origin"] = [200.0, 48.85]
    res = client.post("/demands", json=payload)
    assert res.status_code == 422


def test_demand_rejects_empty_profile() -> None:
    client = TestClient(app)
    payload = _demand_payload()
    payload["profile"] = []
    res = client.post("/demands", json=payload)
    assert res.status_code == 422


def test_import_network_from_bbox(monkeypatch: pytest.MonkeyPatch) -> None:
    client = TestClient(app)

    def _fake_import_osm_bbox(*args, **kwargs):  # noqa: ANN002, ANN003
        return (12, 34)

    monkeypatch.setattr("api.app.main.import_osm_bbox", _fake_import_osm_bbox)
    res = client.post("/networks/import", json={"bbox": [2.3, 48.8, 2.4, 48.9]})
    assert res.status_code == 200
    body = res.json()
    assert body["source"] == "bbox"
    assert body["nodes_count"] == 12
    assert body["edges_count"] == 34


def test_geocode_autocomplete() -> None:
    client = TestClient(app)

    def _fake_fetch_photon_suggestions(query: str, limit: int = 5) -> list[dict]:
        assert query == "Paris"
        assert limit == 3
        return [{"label": "Paris, Ile-de-France, France", "lon": 2.35, "lat": 48.85}]

    from api.app import main as main_module

    original = main_module.fetch_photon_suggestions
    try:
        main_module.fetch_photon_suggestions = _fake_fetch_photon_suggestions
        res = client.get("/geocode/autocomplete", params={"q": "Paris", "limit": 3})
    finally:
        main_module.fetch_photon_suggestions = original

    assert res.status_code == 200
    body = res.json()
    assert body["query"] == "Paris"
    assert len(body["suggestions"]) == 1
    assert body["suggestions"][0]["label"] == "Paris, Ile-de-France, France"


def test_geocode_autocomplete_service_failure() -> None:
    client = TestClient(app)
    from api.app import main as main_module

    original = main_module.fetch_photon_suggestions
    try:
        def _boom(query: str, limit: int = 5) -> list[dict]:
            raise RuntimeError("boom")

        main_module.fetch_photon_suggestions = _boom
        res = client.get("/geocode/autocomplete", params={"q": "Paris"})
    finally:
        main_module.fetch_photon_suggestions = original

    assert res.status_code == 502


def test_end_to_end_pipeline_with_diff() -> None:
    client = TestClient(app)
    now = datetime.now(timezone.utc)
    osm_file = Path("api/tests/.tmp_e2e_network.osm")
    osm_file.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<osm version="0.6">
  <node id="1001" lat="48.8500" lon="2.3500" />
  <node id="1002" lat="48.8550" lon="2.3550" />
  <node id="1003" lat="48.8600" lon="2.3600" />
  <way id="42">
    <nd ref="1001" />
    <nd ref="1002" />
    <nd ref="1003" />
    <tag k="highway" v="residential" />
  </way>
</osm>
""",
        encoding="utf-8",
    )
    try:
        import_res = client.post("/networks/import", json={"osm_file": str(osm_file)})
        assert import_res.status_code == 200
        demand = client.post(
            "/demands",
            json={
                "origin": [2.35, 48.85],
                "destination": [2.36, 48.86],
                "start_time": now.isoformat(),
                "end_time": (now + timedelta(hours=1)).isoformat(),
                "bin_minutes": 5,
                "profile": [
                    {
                        "from_time": now.isoformat(),
                        "to_time": (now + timedelta(hours=1)).isoformat(),
                        "veh_per_hour": 600,
                    }
                ],
            },
        ).json()

        baseline_run = client.post(
            "/runs", json={"demand_id": demand["demand_id"], "scenario_id": None}
        ).json()
        run_simulation_task(baseline_run["run_id"])

        scenario = client.post("/scenarios", json={"name": "e2e-scenario"}).json()
        patch_res = client.post(
            f"/scenarios/{scenario['scenario_id']}/patches",
            json={
                "patch_type": "ADD_EDGE",
                "from_coord": [2.35, 48.85],
                "to_coord": [2.36, 48.86],
                "attributes": {
                    "edge_id": "shortcut",
                    "source": "1001",
                    "target": "1003",
                    "length_km": 0.3,
                    "speed_kph": 50,
                    "capacity_vph": 900,
                },
            },
        )
        assert patch_res.status_code == 200
        scenario_run = client.post(
            "/runs",
            json={"demand_id": demand["demand_id"], "scenario_id": scenario["scenario_id"]},
        ).json()
        run_simulation_task(scenario_run["run_id"])

        before_edges = client.get(f"/runs/{baseline_run['run_id']}/edges", params={"time_bin": 0})
        after_edges = client.get(f"/runs/{scenario_run['run_id']}/edges", params={"time_bin": 0})
        diff_edges = client.get(
            "/diff/edges",
            params={
                "run_before": baseline_run["run_id"],
                "run_after": scenario_run["run_id"],
                "time_bin": 0,
            },
        )
        assert before_edges.status_code == 200
        assert after_edges.status_code == 200
        assert diff_edges.status_code == 200
        assert before_edges.json()["type"] == "FeatureCollection"
        assert after_edges.json()["type"] == "FeatureCollection"
        assert diff_edges.json()["type"] == "FeatureCollection"
    finally:
        try:
            osm_file.unlink()
        except FileNotFoundError:
            pass
