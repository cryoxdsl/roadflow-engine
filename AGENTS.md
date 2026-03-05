# AGENTS.md — Traffic Simulation (meso, dynamic, async)

This repository contains a web app that:
- imports a road network for a 20km x 20km area (OSM),
- simulates mesoscopic dynamic traffic (flows, not vehicles) between A -> B,
- supports scenario editing (modify/add segments),
- runs simulations asynchronously (jobs) and exposes results per time-bin,
- visualizes flows/congestion on a map (MapLibre).

## Golden rules
- Keep tasks small and verifiable.
- Never change API contracts without updating OpenAPI + web client.
- Always provide a command to validate your changes (`make test` at minimum).
- Prefer simple, readable solutions. Avoid over-engineering.

---

## Repo structure (expected)
- `api/`       FastAPI app (REST API, DB access, GeoJSON results)
- `worker/`    Celery worker (compute jobs)
- `web/`       React + MapLibre UI
- `db/`        SQL migrations / seed scripts
- `docs/`      Specs, diagrams, notes
- `docker-compose.yml`
- `Makefile`

If something is missing, create it following this layout.

---

## Tech stack
- API: Python 3.11+, FastAPI, SQLAlchemy, Alembic
- Worker: Celery + Redis
- DB: PostgreSQL + PostGIS
- Web: React + Vite + MapLibre GL
- Tests: Pytest (api/worker), Vitest (web optional)

---

## Local development commands
Use these commands (create them if absent):

### Start everything
- `make dev`  
  Starts PostGIS + Redis + API + Worker + Web via docker compose.

### Tests
- `make test`  
  Runs backend unit tests + basic integration checks.
- `make lint`  
  Runs formatting + linting (ruff/black) for Python.

### DB
- `make db-migrate`  
  Applies migrations.
- `make db-reset`  
  Drops/recreates schema (dev only).

### Web
- `make web-dev`  
  Starts only the web dev server (expects API running).

If you add a new command, document it in README and keep names consistent.

---

## API contracts (must not break)
### Demand
- `POST /demands` creates an OD A->B dynamic demand profile (time-bins).
- Fields: origin, destination, start_time, end_time, bin_minutes, profile[].
- Profile uses time ranges + `veh_per_hour` (server converts to veh/bin).

### Scenario
- `POST /scenarios`
- `POST /scenarios/{scenario_id}/patches`
Patch types supported:
- `MODIFY_EDGE` (edge_id + changes)
- `ADD_EDGE` (from/to coords + attributes)

### Runs (async)
- `POST /runs` enqueues a job and returns `{run_id, status}`.
- `GET /runs/{run_id}` returns status/progress/message/timestamps.

### Results
- `GET /runs/{run_id}/edges?time_bin=k` returns GeoJSON FeatureCollection of edges
  with per-edge properties (flow_vph, queue_veh, delay_s, v_over_c, speed_kph).
- `GET /diff/edges?run_before=...&run_after=...&time_bin=k` returns GeoJSON with deltas.

All endpoints must be reflected in OpenAPI (FastAPI auto-doc is fine).

---

## Simulation model (MVP)
Mesoscopic dynamic, time-bins (default 5 minutes):
- Routing: `DYNAMIC_PER_BIN` for new inflows each bin (A* or Dijkstra).
- Congestion: queue + capacity per edge:
  - outflow = min(queue + inflow, cap_bin)
  - queue_next = queue + inflow - outflow
- Delay derived from queue/capacity (simple, explainable).
- Persist results per edge and per bin into `edge_results`.

### Units (keep consistent)
- speed: kph
- capacity: vehicles per hour (vph) in DB, convert to vehicles per bin at runtime
- delay: seconds
- geometry: WGS84 lon/lat (EPSG:4326)

---

## Defaults / enrichment for OSM
OSM data may miss `lanes` and `maxspeed`.
Implement defaults based on `highway` type:
- default speed_kph
- default lanes
- capacity_vph = lanes * capacity_per_lane (configurable)

Keep defaults in a single config module and document them in `docs/`.

---

## Database conventions
- Use PostGIS geometry:
  - nodes.geom: POINT (EPSG:4326)
  - edges.geom: LINESTRING (EPSG:4326)
- Indexes:
  - GIST index on geom columns
  - btree indexes on `(run_id, time_bin)` and `(run_id, edge_id)` for `edge_results`

Do not store huge GeoJSON blobs. Always reference edge_id and join with edges table.

---

## Coding standards
### Python
- Use type hints.
- Use `ruff` + `black` (or ruff format) consistently.
- Prefer small pure functions for the simulation core.
- Separate concerns:
  - `api/` should not contain simulation logic
  - `worker/` calls `sim/` module and persists results
  - `sim/` module contains the simulation engine + routing utilities

### Frontend
- Keep map rendering fast:
  - Prefer server-provided GeoJSON per bin
  - Avoid re-creating layers every tick; update sources
- Keep UI simple:
  - A/B selection
  - Profile editor (basic time ranges)
  - Run button
  - Status/progress polling
  - Slider for time bins
  - Toggle: baseline / scenario / diff

---

## Testing requirements (minimum)
- Unit tests for the simulation engine on a tiny graph:
  - verifies queue build-up under low capacity
  - verifies that increasing capacity reduces queue/delay
  - verifies dynamic rerouting chooses alternate path when a path is congested
- API tests:
  - creating a demand
  - enqueueing a run (job mocked ok)
  - fetching GeoJSON results (from seeded DB)

Every PR should run `make test` successfully.

---

## Performance requirements (MVP targets)
- 20km x 20km area typical run:
  - bins: 24 (2 hours @ 5min)
  - edges: up to tens of thousands
- Target: complete a run within ~seconds to < 2 minutes on a dev machine.
If too slow:
- cache graph in worker process
- optimize routing calls (reuse, limit recomputations)
- consider simplifying network for display (not for sim)

---

## How to work (task format)
When implementing a feature, include:
- summary of changes
- files changed
- how to run/verify (`make test`, curl examples)
- any schema changes + migration notes

Avoid large refactors unless explicitly required.

---

## Safety / correctness notes
- Always validate inputs (coordinates, time ranges, bin size).
- Handle failure paths: mark runs as FAILED with an error message.
- Worker must be idempotent-ish: rerunning a failed job should not corrupt results.
- Do not block the API on long computations: runs are async only.

End of AGENTS.md