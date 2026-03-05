# roadflow-engine

Traffic simulation MVP with FastAPI + Celery + PostGIS + React/MapLibre.

## Commands

- `make dev` starts db, redis, api, worker, web.
- `make test` runs Python tests.
- `make lint` runs ruff checks.
- `make db-migrate` applies alembic migrations (run after `make dev` so `api` is up).
- `make db-reset` resets public schema (dev only).
- `make web-dev` starts only web dev server via docker compose.
- `make osm-import OSM_FILE=./data/area.osm` imports OSM XML into `nodes`/`edges`.
- `make osm-import-bbox MIN_LON=... MIN_LAT=... MAX_LON=... MAX_LAT=...` fetches from Overpass and imports.

## Quick start

```bash
python -m venv .venv
. .venv/Scripts/activate
pip install -e .[dev]
make test
```

## Notes

- API contracts and architecture follow `AGENTS.md`.
- API persistence uses SQLAlchemy and Alembic migrations.
- OSM missing attributes are enriched via defaults from `sim/defaults.py`.
- API endpoint `POST /networks/import` accepts either `osm_file` or `bbox`.
- API endpoint `GET /runs/{run_id}/bins` returns available time-bin bounds for results.
