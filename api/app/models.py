from __future__ import annotations

from datetime import datetime

from geoalchemy2 import Geometry
from sqlalchemy import (
    JSON,
    BigInteger,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


POINT_GEOM_TYPE = JSON().with_variant(Geometry("POINT", srid=4326), "postgresql")
LINE_GEOM_TYPE = JSON().with_variant(Geometry("LINESTRING", srid=4326), "postgresql")


class Demand(Base):
    __tablename__ = "demands"

    demand_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Scenario(Base):
    __tablename__ = "scenarios"

    scenario_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ScenarioPatch(Base):
    __tablename__ = "scenario_patches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scenario_id: Mapped[str] = mapped_column(
        ForeignKey("scenarios.scenario_id", ondelete="CASCADE")
    )
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Run(Base):
    __tablename__ = "runs"

    run_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    demand_id: Mapped[str] = mapped_column(ForeignKey("demands.demand_id"), nullable=False)
    scenario_id: Mapped[str | None] = mapped_column(
        ForeignKey("scenarios.scenario_id"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    progress: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Node(Base):
    __tablename__ = "nodes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    osm_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    geom: Mapped[dict] = mapped_column(POINT_GEOM_TYPE, nullable=False)


class Edge(Base):
    __tablename__ = "edges"

    edge_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    source: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    target: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    length_km: Mapped[float] = mapped_column(Float, nullable=False)
    speed_kph: Mapped[float] = mapped_column(Float, nullable=False)
    capacity_vph: Mapped[float] = mapped_column(Float, nullable=False)
    lanes: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    highway: Mapped[str] = mapped_column(String(32), nullable=False, default="residential")
    geom: Mapped[dict] = mapped_column(LINE_GEOM_TYPE, nullable=False)


class EdgeResult(Base):
    __tablename__ = "edge_results"
    __table_args__ = (
        UniqueConstraint("run_id", "edge_id", "time_bin", name="uq_edge_results_run_edge_bin"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.run_id", ondelete="CASCADE"), index=True)
    edge_id: Mapped[str] = mapped_column(ForeignKey("edges.edge_id"), index=True)
    time_bin: Mapped[int] = mapped_column(Integer, index=True)
    flow_vph: Mapped[float] = mapped_column(Float, nullable=False)
    queue_veh: Mapped[float] = mapped_column(Float, nullable=False)
    delay_s: Mapped[float] = mapped_column(Float, nullable=False)
    v_over_c: Mapped[float] = mapped_column(Float, nullable=False)
    speed_kph: Mapped[float] = mapped_column(Float, nullable=False)
