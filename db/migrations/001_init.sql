CREATE EXTENSION IF NOT EXISTS postgis;
CREATE SCHEMA IF NOT EXISTS public;

CREATE TABLE IF NOT EXISTS public.demands (
  demand_id VARCHAR(36) PRIMARY KEY,
  payload JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS public.scenarios (
  scenario_id VARCHAR(36) PRIMARY KEY,
  name VARCHAR(200) NOT NULL,
  created_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS public.scenario_patches (
  id BIGSERIAL PRIMARY KEY,
  scenario_id VARCHAR(36) NOT NULL REFERENCES public.scenarios(scenario_id) ON DELETE CASCADE,
  payload JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS public.runs (
  run_id VARCHAR(36) PRIMARY KEY,
  demand_id VARCHAR(36) NOT NULL REFERENCES public.demands(demand_id),
  scenario_id VARCHAR(36) REFERENCES public.scenarios(scenario_id),
  status VARCHAR(20) NOT NULL,
  progress DOUBLE PRECISION NOT NULL DEFAULT 0,
  message TEXT,
  created_at TIMESTAMPTZ NOT NULL,
  started_at TIMESTAMPTZ,
  finished_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS public.nodes (
  id BIGSERIAL PRIMARY KEY,
  osm_id BIGINT,
  geom geometry(POINT, 4326) NOT NULL
);

CREATE TABLE IF NOT EXISTS public.edges (
  edge_id VARCHAR(64) PRIMARY KEY,
  source VARCHAR(64) NOT NULL,
  target VARCHAR(64) NOT NULL,
  length_km DOUBLE PRECISION NOT NULL,
  speed_kph DOUBLE PRECISION NOT NULL,
  capacity_vph DOUBLE PRECISION NOT NULL,
  lanes INTEGER NOT NULL DEFAULT 1,
  highway VARCHAR(32) NOT NULL DEFAULT 'residential',
  geom geometry(LINESTRING, 4326) NOT NULL
);

CREATE TABLE IF NOT EXISTS public.edge_results (
  id BIGSERIAL PRIMARY KEY,
  run_id VARCHAR(36) NOT NULL REFERENCES public.runs(run_id) ON DELETE CASCADE,
  edge_id VARCHAR(64) NOT NULL REFERENCES public.edges(edge_id),
  time_bin INTEGER NOT NULL,
  flow_vph DOUBLE PRECISION NOT NULL,
  queue_veh DOUBLE PRECISION NOT NULL,
  delay_s DOUBLE PRECISION NOT NULL,
  v_over_c DOUBLE PRECISION NOT NULL,
  speed_kph DOUBLE PRECISION NOT NULL,
  CONSTRAINT uq_edge_results_run_edge_bin UNIQUE (run_id, edge_id, time_bin)
);

CREATE INDEX IF NOT EXISTS idx_nodes_geom ON public.nodes USING GIST (geom);
CREATE INDEX IF NOT EXISTS idx_edges_geom ON public.edges USING GIST (geom);
CREATE INDEX IF NOT EXISTS idx_edges_source ON public.edges (source);
CREATE INDEX IF NOT EXISTS idx_edges_target ON public.edges (target);
CREATE INDEX IF NOT EXISTS idx_edge_results_run_bin ON public.edge_results (run_id, time_bin);
CREATE INDEX IF NOT EXISTS idx_edge_results_run_edge ON public.edge_results (run_id, edge_id);
