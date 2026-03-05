from __future__ import annotations

from pathlib import Path
from urllib.error import URLError

import pytest

from api.app.db import SessionLocal, reset_db
from api.app.models import Edge, Node
from api.app.osm_import import download_osm_xml_bbox, import_osm_xml


@pytest.fixture(autouse=True)
def clean_db() -> None:
    reset_db()


def test_import_osm_xml_applies_defaults() -> None:
    osm_file = Path("api/tests/.tmp_tiny.osm")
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
        with SessionLocal() as session:
            nodes_count, edges_count = import_osm_xml(
                session, str(osm_file), clear_existing=True
            )
            db_nodes = session.query(Node).count()
            db_edges = session.query(Edge).count()
            edge = session.get(Edge, "42:1001->1002")

        assert nodes_count == 2
        assert edges_count == 2
        assert db_nodes == 2
        assert db_edges == 2
        assert edge is not None
        assert edge.speed_kph == 30.0
        assert edge.lanes == 1
        assert edge.capacity_vph == 900.0
    finally:
        try:
            osm_file.unlink()
        except FileNotFoundError:
            pass


def test_overpass_fallback_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"count": 0}

    class _FakeResponse:
        def __init__(self, body: str) -> None:
            self._body = body

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb) -> None:
            return None

        def read(self) -> bytes:
            return self._body.encode("utf-8")

    def _fake_urlopen(request, timeout=90):  # noqa: ANN001, ARG001
        calls["count"] += 1
        url = getattr(request, "full_url", "")
        if "overpass-api.de" in url:
            raise URLError("primary down")
        return _FakeResponse("<osm version='0.6'></osm>")

    monkeypatch.setattr("api.app.osm_import.urlopen", _fake_urlopen)
    xml_text = download_osm_xml_bbox(min_lon=2.3, min_lat=48.8, max_lon=2.31, max_lat=48.81)
    assert "<osm" in xml_text
    assert calls["count"] >= 2
