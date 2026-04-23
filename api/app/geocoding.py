from __future__ import annotations

import json
from urllib.parse import urlencode
from urllib.request import Request, urlopen

PHOTON_BASE_URL = "https://photon.komoot.io/api"


def fetch_photon_suggestions(query: str, limit: int = 5) -> list[dict]:
    params = urlencode({"q": query, "limit": limit})
    request = Request(
        f"{PHOTON_BASE_URL}?{params}",
        headers={"Accept": "application/json", "User-Agent": "roadflow-engine/0.1"},
    )
    with urlopen(request, timeout=5) as response:  # nosec: B310 - static trusted host
        payload = json.load(response)

    suggestions: list[dict] = []
    features = payload.get("features", []) if isinstance(payload, dict) else []
    for feature in features:
        if not isinstance(feature, dict):
            continue
        geometry = feature.get("geometry", {})
        coordinates = geometry.get("coordinates", []) if isinstance(geometry, dict) else []
        if not isinstance(coordinates, list) or len(coordinates) < 2:
            continue
        lon = float(coordinates[0])
        lat = float(coordinates[1])
        properties = feature.get("properties", {})
        if not isinstance(properties, dict):
            properties = {}

        name = str(properties.get("name", "")).strip()
        city = str(properties.get("city", "")).strip()
        state = str(properties.get("state", "")).strip()
        country = str(properties.get("country", "")).strip()
        parts = [part for part in (name, city, state, country) if part]
        label = ", ".join(parts) if parts else f"{lon:.5f}, {lat:.5f}"

        suggestions.append({"label": label, "lon": lon, "lat": lat})
    return suggestions
