"""init schema

Revision ID: 0001_init
Revises:
Create Date: 2026-03-05
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from geoalchemy2 import Geometry


revision = "0001_init"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    dialect = op.get_bind().dialect.name
    is_postgres = dialect == "postgresql"

    if is_postgres:
        op.execute("CREATE EXTENSION IF NOT EXISTS postgis")
    op.execute("CREATE SCHEMA IF NOT EXISTS public")

    op.create_table(
        "demands",
        sa.Column("demand_id", sa.String(length=36), primary_key=True),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        schema="public",
    )
    op.create_table(
        "scenarios",
        sa.Column("scenario_id", sa.String(length=36), primary_key=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        schema="public",
    )
    op.create_table(
        "scenario_patches",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("scenario_id", sa.String(length=36), sa.ForeignKey("public.scenarios.scenario_id", ondelete="CASCADE"), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        schema="public",
    )
    op.create_table(
        "runs",
        sa.Column("run_id", sa.String(length=36), primary_key=True),
        sa.Column("demand_id", sa.String(length=36), sa.ForeignKey("public.demands.demand_id"), nullable=False),
        sa.Column("scenario_id", sa.String(length=36), sa.ForeignKey("public.scenarios.scenario_id"), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("progress", sa.Float(), nullable=False, server_default="0"),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        schema="public",
    )
    op.create_table(
        "nodes",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("osm_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "geom",
            Geometry("POINT", srid=4326) if is_postgres else sa.JSON(),
            nullable=False,
        ),
        schema="public",
    )
    op.create_table(
        "edges",
        sa.Column("edge_id", sa.String(length=64), primary_key=True),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("target", sa.String(length=64), nullable=False),
        sa.Column("length_km", sa.Float(), nullable=False),
        sa.Column("speed_kph", sa.Float(), nullable=False),
        sa.Column("capacity_vph", sa.Float(), nullable=False),
        sa.Column("lanes", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("highway", sa.String(length=32), nullable=False, server_default="residential"),
        sa.Column(
            "geom",
            Geometry("LINESTRING", srid=4326) if is_postgres else sa.JSON(),
            nullable=False,
        ),
        schema="public",
    )
    op.create_table(
        "edge_results",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("run_id", sa.String(length=36), sa.ForeignKey("public.runs.run_id", ondelete="CASCADE"), nullable=False),
        sa.Column("edge_id", sa.String(length=64), sa.ForeignKey("public.edges.edge_id"), nullable=False),
        sa.Column("time_bin", sa.Integer(), nullable=False),
        sa.Column("flow_vph", sa.Float(), nullable=False),
        sa.Column("queue_veh", sa.Float(), nullable=False),
        sa.Column("delay_s", sa.Float(), nullable=False),
        sa.Column("v_over_c", sa.Float(), nullable=False),
        sa.Column("speed_kph", sa.Float(), nullable=False),
        sa.UniqueConstraint("run_id", "edge_id", "time_bin", name="uq_edge_results_run_edge_bin"),
        schema="public",
    )
    op.create_index("idx_edge_results_run_bin", "edge_results", ["run_id", "time_bin"], schema="public")
    op.create_index("idx_edge_results_run_edge", "edge_results", ["run_id", "edge_id"], schema="public")
    op.create_index("idx_edges_source", "edges", ["source"], schema="public")
    op.create_index("idx_edges_target", "edges", ["target"], schema="public")
    if is_postgres:
        op.create_index("idx_nodes_geom", "nodes", ["geom"], schema="public", postgresql_using="gist")
        op.create_index("idx_edges_geom", "edges", ["geom"], schema="public", postgresql_using="gist")


def downgrade() -> None:
    dialect = op.get_bind().dialect.name
    is_postgres = dialect == "postgresql"

    if is_postgres:
        op.drop_index("idx_edges_geom", table_name="edges", schema="public")
        op.drop_index("idx_nodes_geom", table_name="nodes", schema="public")
    op.drop_index("idx_edges_target", table_name="edges", schema="public")
    op.drop_index("idx_edges_source", table_name="edges", schema="public")
    op.drop_index("idx_edge_results_run_edge", table_name="edge_results", schema="public")
    op.drop_index("idx_edge_results_run_bin", table_name="edge_results", schema="public")
    op.drop_table("edge_results", schema="public")
    op.drop_table("edges", schema="public")
    op.drop_table("nodes", schema="public")
    op.drop_table("runs", schema="public")
    op.drop_table("scenario_patches", schema="public")
    op.drop_table("scenarios", schema="public")
    op.drop_table("demands", schema="public")
