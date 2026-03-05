.PHONY: dev test lint db-migrate db-reset web-dev osm-import osm-import-bbox

dev:
	docker compose up --build

test:
	python -m pytest api/tests sim/tests -q

lint:
	ruff check .
	ruff format --check .

db-migrate:
	docker compose exec -T api alembic -c db/alembic.ini upgrade head

db-reset:
	docker compose exec db psql -U roadflow -d roadflow -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"

web-dev:
	docker compose run --service-ports --rm web npm run dev -- --host 0.0.0.0

osm-import:
	python -m api.app.osm_import --osm-file $(OSM_FILE)

osm-import-bbox:
	python -m api.app.osm_import --bbox $(MIN_LON) $(MIN_LAT) $(MAX_LON) $(MAX_LAT)
