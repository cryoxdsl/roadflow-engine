from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from api.app.models import Base
from api.app.repository import create_demand, create_run, get_edge_features
from worker.app.tasks import run_simulation_task


def _postgres_url() -> str | None:
    url = os.getenv("ROADFLOW_DATABASE_URL") or os.getenv("DATABASE_URL")
    if not url or not url.startswith("postgresql"):
        return None
    return url


@pytest.mark.integration
def test_postgis_edge_geometry_round_trip() -> None:
    url = _postgres_url()
    if not url:
        pytest.skip("PostgreSQL URL not configured for integration test")

    engine = create_engine(url, future=True)
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS postgis")
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
    except SQLAlchemyError as exc:
        pytest.skip(f"PostgreSQL/PostGIS unavailable: {exc}")

    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    with SessionLocal() as session:
        demand_id = create_demand(
            session,
            {
                "origin": [2.35, 48.85],
                "destination": [2.36, 48.86],
                "start_time": "2026-03-05T10:00:00+00:00",
                "end_time": "2026-03-05T11:00:00+00:00",
                "bin_minutes": 5,
                "profile": [],
            },
        )
        run = create_run(session, demand_id, None)
        run_simulation_task(run.run_id)
        features = get_edge_features(session, run.run_id, 0)

    assert len(features) >= 1
    assert features[0]["geometry"]["type"] == "LineString"
