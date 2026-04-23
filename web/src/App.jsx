import { useEffect, useMemo, useRef, useState } from "react";
import maplibregl from "maplibre-gl";

const apiBase = import.meta.env.VITE_API_BASE_URL || "http://localhost:8000";
const emptyFeatureCollection = { type: "FeatureCollection", features: [] };
const localMapStyle = {
  version: 8,
  sources: {},
  layers: [
    {
      id: "background",
      type: "background",
      paint: {
        "background-color": "#e2e8f0",
      },
    },
  ],
};

function toIsoWithOffset(baseIso, minutesOffset) {
  const date = new Date(baseIso);
  date.setMinutes(date.getMinutes() + minutesOffset);
  return date.toISOString();
}

function toValidIso(value) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return new Date().toISOString();
  return date.toISOString();
}

function bboxFromCenterRadius(lon, lat, radiusKm) {
  const safeRadius = Math.max(0.05, Number(radiusKm) || 0.05);
  const latDelta = safeRadius / 111.32;
  const cosLat = Math.cos((lat * Math.PI) / 180);
  const lonDelta = safeRadius / Math.max(0.000001, 111.32 * Math.abs(cosLat));
  return {
    minLon: lon - lonDelta,
    minLat: lat - latDelta,
    maxLon: lon + lonDelta,
    maxLat: lat + latDelta,
  };
}

function normalizeNodeId(value) {
  if (value === null || value === undefined) return "";
  return String(value);
}

function edgeEndpointIds(feature) {
  const props = feature?.properties || {};
  const source = normalizeNodeId(props.source);
  const target = normalizeNodeId(props.target);
  if (source && target) return { source, target };

  const edgeId = String(props.edge_id || "");
  const parsed = edgeId.match(/:(.+)->(.+)$/);
  if (parsed) {
    return { source: normalizeNodeId(parsed[1]), target: normalizeNodeId(parsed[2]) };
  }

  const coords = feature?.geometry?.coordinates;
  if (!Array.isArray(coords) || coords.length < 2) return null;
  const first = coords[0];
  const last = coords[coords.length - 1];
  if (!Array.isArray(first) || !Array.isArray(last) || first.length < 2 || last.length < 2) return null;
  const sourceCoord = `${Number(first[0]).toFixed(6)},${Number(first[1]).toFixed(6)}`;
  const targetCoord = `${Number(last[0]).toFixed(6)},${Number(last[1]).toFixed(6)}`;
  return { source: sourceCoord, target: targetCoord };
}

function endpointsFromEdgeId(edgeId) {
  const parsed = String(edgeId || "").match(/:(.+)->(.+)$/);
  if (!parsed) return { source: "", target: "" };
  return { source: normalizeNodeId(parsed[1]), target: normalizeNodeId(parsed[2]) };
}

function shortestPathEdges(features, startEdgeId, endEdgeId) {
  const byEdgeId = new Map();
  const undirectedAdj = new Map();
  for (const feature of features || []) {
    const edgeId = String(feature?.properties?.edge_id || "");
    if (!edgeId) continue;
    const endpoints = edgeEndpointIds(feature);
    if (!endpoints) continue;
    byEdgeId.set(edgeId, endpoints);
    const a = endpoints.source;
    const b = endpoints.target;
    if (!undirectedAdj.has(a)) undirectedAdj.set(a, new Set());
    if (!undirectedAdj.has(b)) undirectedAdj.set(b, new Set());
    undirectedAdj.get(a).add({ nextNode: b, edgeId });
    undirectedAdj.get(b).add({ nextNode: a, edgeId });
  }

  const start = byEdgeId.get(startEdgeId);
  const end = byEdgeId.get(endEdgeId);
  if (!start || !end) return [];

  const candidatePairs = [
    [start.source, end.source],
    [start.source, end.target],
    [start.target, end.source],
    [start.target, end.target],
  ];

  let best = null;
  for (const [origin, destination] of candidatePairs) {
    if (origin === destination) {
      const direct = [startEdgeId, endEdgeId];
      if (!best || direct.length < best.length) best = direct;
      continue;
    }

    const queue = [origin];
    const visited = new Set([origin]);
    const parent = new Map();
    let found = false;

    while (queue.length > 0 && !found) {
      const current = queue.shift();
      const neighbors = undirectedAdj.get(current) || new Set();
      for (const connection of neighbors) {
        const nextNode = connection.nextNode;
        if (visited.has(nextNode)) continue;
        visited.add(nextNode);
        parent.set(nextNode, { node: current, edgeId: connection.edgeId });
        if (nextNode === destination) {
          found = true;
          break;
        }
        queue.push(nextNode);
      }
    }

    if (!found) continue;
    const pathEdges = [];
    let cursor = destination;
    while (cursor !== origin) {
      const parentInfo = parent.get(cursor);
      if (!parentInfo) break;
      pathEdges.push(parentInfo.edgeId);
      cursor = parentInfo.node;
    }
    pathEdges.reverse();
    if (!best || pathEdges.length < best.length) best = pathEdges;
  }

  if (!best) return [];
  const deduped = Array.from(new Set([startEdgeId, ...best, endEdgeId]));
  return deduped;
}

function createModifyPatch(id) {
  return {
    id,
    patchType: "MODIFY_EDGE",
    edgeId: "",
    source: "",
    target: "",
    lengthKm: "",
    speedKph: "",
    capacityVph: "300",
  };
}

function createAddPatch(id) {
  return {
    id,
    patchType: "ADD_EDGE",
    edgeId: "",
    source: "1001",
    target: "1003",
    lengthKm: "0.5",
    speedKph: "50",
    capacityVph: "900",
    lanes: "1",
    highway: "residential",
    fromLon: "2.35",
    fromLat: "48.85",
    toLon: "2.36",
    toLat: "48.86",
  };
}

export default function App() {
  const mapRef = useRef(null);
  const mapInstanceRef = useRef(null);
  const popupRef = useRef(null);
  const hoverPopupRef = useRef(null);
  const autoFitKeyRef = useRef("");
  const wasAnyRunActiveRef = useRef(false);
  const resizeStartRef = useRef({ x: 0, width: 320 });
  const selectionModeRef = useRef("toggle");
  const pathSelectionStartEdgeIdRef = useRef("");
  const currentFeaturesRef = useRef([]);
  const lastFeatureCollectionRef = useRef(emptyFeatureCollection);
  const [originLon, setOriginLon] = useState(2.35);
  const [originLat, setOriginLat] = useState(48.85);
  const [destinationLon, setDestinationLon] = useState(2.36);
  const [destinationLat, setDestinationLat] = useState(48.86);
  const [startTime, setStartTime] = useState(() => new Date().toISOString().slice(0, 16));
  const [durationMinutes, setDurationMinutes] = useState(120);
  const [binMinutes, setBinMinutes] = useState(5);
  const [profileRows, setProfileRows] = useState([
    { id: 1, fromMinute: 0, toMinute: 120, vehPerHour: 600 },
  ]);
  const [profilePreset, setProfilePreset] = useState("flat");
  const [bboxMinLon, setBboxMinLon] = useState(2.30);
  const [bboxMinLat, setBboxMinLat] = useState(48.80);
  const [bboxMaxLon, setBboxMaxLon] = useState(2.40);
  const [bboxMaxLat, setBboxMaxLat] = useState(48.90);
  const [addressQuery, setAddressQuery] = useState("Paris, France");
  const [addressSuggestions, setAddressSuggestions] = useState([]);
  const [isLoadingAddressSuggestions, setIsLoadingAddressSuggestions] = useState(false);
  const [radiusKm, setRadiusKm] = useState(1.5);
  const [geocodeMessage, setGeocodeMessage] = useState("");
  const [networkClearExisting, setNetworkClearExisting] = useState(true);
  const [isImportingNetwork, setIsImportingNetwork] = useState(false);
  const [networkImportMessage, setNetworkImportMessage] = useState("");
  const [scenarioEnabled, setScenarioEnabled] = useState(true);
  const [scenarioPatches, setScenarioPatches] = useState([createModifyPatch(1)]);
  const [baselineRunId, setBaselineRunId] = useState("");
  const [scenarioRunId, setScenarioRunId] = useState("");
  const [existingBaselineRunId, setExistingBaselineRunId] = useState("");
  const [viewMode, setViewMode] = useState("baseline");
  const [runStatuses, setRunStatuses] = useState({});
  const [runBins, setRunBins] = useState({});
  const [isRunning, setIsRunning] = useState(false);
  const [statusRefreshTick, setStatusRefreshTick] = useState(0);
  const [error, setError] = useState("");
  const [mapReady, setMapReady] = useState(true);
  const [mapFallback, setMapFallback] = useState(false);
  const [mapFeatureCount, setMapFeatureCount] = useState(0);
  const [currentFeatureCollection, setCurrentFeatureCollection] = useState(emptyFeatureCollection);
  const [autoFitEnabled, setAutoFitEnabled] = useState(true);
  const [timeBin, setTimeBin] = useState(0);
  const [selectedEdgeIds, setSelectedEdgeIds] = useState([]);
  const [selectionMode, setSelectionMode] = useState("toggle");
  const [pathSelectionStartEdgeId, setPathSelectionStartEdgeId] = useState("");
  const [batchModifyPatch, setBatchModifyPatch] = useState({
    source: "",
    target: "",
    lengthKm: "",
    speedKph: "",
    capacityVph: "300",
  });
  const [panelWidth, setPanelWidth] = useState(320);
  const [isResizingPanel, setIsResizingPanel] = useState(false);

  const effectiveStartIso = useMemo(() => toValidIso(startTime), [startTime]);
  const effectiveEndIso = useMemo(
    () => toIsoWithOffset(effectiveStartIso, durationMinutes),
    [effectiveStartIso, durationMinutes]
  );

  const expectedBins = useMemo(() => {
    const totalMinutes = Math.max(1, durationMinutes);
    return Math.max(1, Math.ceil(totalMinutes / Math.max(1, binMinutes)));
  }, [durationMinutes, binMinutes]);

  useEffect(() => {
    selectionModeRef.current = selectionMode;
  }, [selectionMode]);

  useEffect(() => {
    pathSelectionStartEdgeIdRef.current = pathSelectionStartEdgeId;
  }, [pathSelectionStartEdgeId]);

  useEffect(() => {
    currentFeaturesRef.current = currentFeatureCollection?.features || [];
  }, [currentFeatureCollection]);

  useEffect(() => {
    const query = String(addressQuery || "").trim();
    if (query.length < 2) {
      setAddressSuggestions([]);
      setIsLoadingAddressSuggestions(false);
      return undefined;
    }

    let cancelled = false;
    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      setIsLoadingAddressSuggestions(true);
      try {
        const response = await fetch(
          `${apiBase}/geocode/autocomplete?q=${encodeURIComponent(query)}&limit=5`,
          { signal: controller.signal }
        );
        if (!response.ok) throw new Error("Address autocomplete failed.");
        const body = await response.json();
        const suggestions = Array.isArray(body?.suggestions) ? body.suggestions : [];
        if (!cancelled) setAddressSuggestions(suggestions);
      } catch (suggestionError) {
        if (!cancelled && suggestionError?.name !== "AbortError") {
          setAddressSuggestions([]);
        }
      } finally {
        if (!cancelled) setIsLoadingAddressSuggestions(false);
      }
    }, 250);

    return () => {
      cancelled = true;
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [addressQuery]);

  function updateProfileRow(id, field, value) {
    setProfileRows((rows) =>
      rows.map((row) => (row.id === id ? { ...row, [field]: Number(value) } : row))
    );
  }

  function addProfileRow() {
    setProfileRows((rows) => {
      const maxId = rows.length > 0 ? Math.max(...rows.map((row) => row.id)) : 0;
      return [
        ...rows,
        {
          id: maxId + 1,
          fromMinute: 0,
          toMinute: Math.max(1, durationMinutes),
          vehPerHour: 300,
        },
      ];
    });
  }

  function removeProfileRow(id) {
    setProfileRows((rows) => (rows.length > 1 ? rows.filter((row) => row.id !== id) : rows));
  }

  function applyProfilePreset() {
    const duration = Math.max(1, durationMinutes);
    const quarter = Math.max(1, Math.floor(duration / 4));
    const half = Math.max(2, Math.floor(duration / 2));
    if (profilePreset === "flat") {
      setProfileRows([{ id: 1, fromMinute: 0, toMinute: duration, vehPerHour: 600 }]);
      return;
    }
    if (profilePreset === "peak_am") {
      setProfileRows([
        { id: 1, fromMinute: 0, toMinute: quarter, vehPerHour: 350 },
        { id: 2, fromMinute: quarter, toMinute: half, vehPerHour: 1000 },
        { id: 3, fromMinute: half, toMinute: duration, vehPerHour: 450 },
      ]);
      return;
    }
    setProfileRows([
      { id: 1, fromMinute: 0, toMinute: half, vehPerHour: 450 },
      { id: 2, fromMinute: half, toMinute: Math.max(half + 1, duration - quarter), vehPerHour: 1000 },
      { id: 3, fromMinute: Math.max(half + 1, duration - quarter), toMinute: duration, vehPerHour: 350 },
    ]);
  }

  function buildDemandProfile() {
    const sortedRows = [...profileRows].sort((a, b) => a.fromMinute - b.fromMinute);
    const normalized = sortedRows.map((row, index) => {
      const fromMinute = Math.floor(row.fromMinute);
      const toMinute = Math.floor(row.toMinute);
      const vehPerHour = Number(row.vehPerHour);
      if (!Number.isFinite(fromMinute) || !Number.isFinite(toMinute) || !Number.isFinite(vehPerHour)) {
        throw new Error(`Profile row ${index + 1} has invalid numeric values`);
      }
      if (fromMinute < 0 || toMinute <= fromMinute) {
        throw new Error(`Profile row ${index + 1} has invalid time range`);
      }
      if (toMinute > durationMinutes) {
        throw new Error(`Profile row ${index + 1} exceeds simulation duration`);
      }
      if (vehPerHour < 0) {
        throw new Error(`Profile row ${index + 1} has negative veh/h`);
      }
      return { fromMinute, toMinute, vehPerHour };
    });

    if (normalized[0].fromMinute !== 0) {
      throw new Error("Profile must start at minute 0");
    }
    for (let index = 1; index < normalized.length; index += 1) {
      const previous = normalized[index - 1];
      const current = normalized[index];
      if (current.fromMinute < previous.toMinute) {
        throw new Error(`Profile rows ${index} and ${index + 1} overlap`);
      }
      if (current.fromMinute > previous.toMinute) {
        throw new Error(`Profile rows ${index} and ${index + 1} have a gap`);
      }
    }
    if (normalized[normalized.length - 1].toMinute !== durationMinutes) {
      throw new Error("Profile must end exactly at simulation duration");
    }

    const profile = normalized.map((row) => {
      return {
        from_time: toIsoWithOffset(effectiveStartIso, row.fromMinute),
        to_time: toIsoWithOffset(effectiveStartIso, row.toMinute),
        veh_per_hour: row.vehPerHour,
      };
    });
    return profile;
  }

  function updateScenarioPatch(id, field, value) {
    setScenarioPatches((patches) =>
      patches.map((patch) => (patch.id === id ? { ...patch, [field]: value } : patch))
    );
  }

  function syncSingleSelectionToModifyPatch(selectedIds, features) {
    if (!Array.isArray(selectedIds) || selectedIds.length !== 1) return;
    const selectedEdgeId = String(selectedIds[0] || "");
    if (!selectedEdgeId) return;
    const selectedFeature = (features || []).find(
      (feature) => String(feature?.properties?.edge_id || "") === selectedEdgeId
    );
    const endpoints = edgeEndpointIds(selectedFeature) || endpointsFromEdgeId(selectedEdgeId);
    const source = normalizeNodeId(endpoints?.source || "");
    const target = normalizeNodeId(endpoints?.target || "");

    setScenarioPatches((patches) => {
      const firstModifyIndex = patches.findIndex((patch) => patch.patchType === "MODIFY_EDGE");
      if (firstModifyIndex === -1) return patches;
      const next = [...patches];
      const existing = next[firstModifyIndex];
      next[firstModifyIndex] = {
        ...existing,
        edgeId: selectedEdgeId,
        source: source || existing.source,
        target: target || existing.target,
      };
      return next;
    });
  }

  function addScenarioPatch(type) {
    setScenarioPatches((patches) => {
      const nextId = patches.length > 0 ? Math.max(...patches.map((patch) => patch.id)) + 1 : 1;
      if (type === "ADD_EDGE") return [...patches, createAddPatch(nextId)];
      return [...patches, createModifyPatch(nextId)];
    });
  }

  function removeScenarioPatch(id) {
    setScenarioPatches((patches) => (patches.length > 1 ? patches.filter((patch) => patch.id !== id) : patches));
  }

  function updateBatchModifyPatch(field, value) {
    setBatchModifyPatch((previous) => ({ ...previous, [field]: value }));
  }

  function addSelectedEdgesAsModifyPatches() {
    const deduped = Array.from(new Set(selectedEdgeIds.filter(Boolean)));
    if (deduped.length === 0) {
      setError("Select at least one edge on the map before adding batch MODIFY_EDGE patches.");
      return;
    }
    setError("");
    setScenarioPatches((patches) => {
      const maxId = patches.length > 0 ? Math.max(...patches.map((patch) => patch.id)) : 0;
      const additions = deduped.map((edgeId, index) => ({
        id: maxId + index + 1,
        patchType: "MODIFY_EDGE",
        edgeId,
        source: batchModifyPatch.source,
        target: batchModifyPatch.target,
        lengthKm: batchModifyPatch.lengthKm,
        speedKph: batchModifyPatch.speedKph,
        capacityVph: batchModifyPatch.capacityVph,
      }));
      return [...patches, ...additions];
    });
  }

  function toOptionalNumber(value) {
    if (value === "" || value === null || value === undefined) return null;
    const numberValue = Number(value);
    if (!Number.isFinite(numberValue)) return null;
    return numberValue;
  }

  function buildScenarioPatchPayload(patch) {
    if (patch.patchType === "MODIFY_EDGE") {
      if (!patch.edgeId) throw new Error("MODIFY_EDGE patch requires edge_id");
      const changes = {};
      if (patch.source) changes.source = patch.source;
      if (patch.target) changes.target = patch.target;
      const lengthKm = toOptionalNumber(patch.lengthKm);
      const speedKph = toOptionalNumber(patch.speedKph);
      const capacityVph = toOptionalNumber(patch.capacityVph);
      if (lengthKm !== null) changes.length_km = lengthKm;
      if (speedKph !== null) changes.speed_kph = speedKph;
      if (capacityVph !== null) changes.capacity_vph = capacityVph;
      if (Object.keys(changes).length === 0) {
        throw new Error("MODIFY_EDGE patch requires at least one change");
      }
      return {
        patch_type: "MODIFY_EDGE",
        edge_id: patch.edgeId,
        changes,
      };
    }

    if (!patch.source || !patch.target) {
      throw new Error("ADD_EDGE patch requires source and target");
    }
    const lengthKm = toOptionalNumber(patch.lengthKm);
    const speedKph = toOptionalNumber(patch.speedKph);
    const capacityVph = toOptionalNumber(patch.capacityVph);
    const lanes = toOptionalNumber(patch.lanes);
    const fromLon = toOptionalNumber(patch.fromLon);
    const fromLat = toOptionalNumber(patch.fromLat);
    const toLon = toOptionalNumber(patch.toLon);
    const toLat = toOptionalNumber(patch.toLat);
    if (
      lengthKm === null ||
      speedKph === null ||
      capacityVph === null ||
      fromLon === null ||
      fromLat === null ||
      toLon === null ||
      toLat === null
    ) {
      throw new Error("ADD_EDGE patch has invalid numeric values");
    }

    return {
      patch_type: "ADD_EDGE",
      from_coord: [fromLon, fromLat],
      to_coord: [toLon, toLat],
      attributes: {
        edge_id: patch.edgeId || undefined,
        source: patch.source,
        target: patch.target,
        length_km: lengthKm,
        speed_kph: speedKph,
        capacity_vph: capacityVph,
        lanes: lanes ?? 1,
        highway: patch.highway || "residential",
      },
    };
  }

  function featureBounds(featureCollection) {
    const bounds = new maplibregl.LngLatBounds();
    let hasPoint = false;
    for (const feature of featureCollection.features || []) {
      const coordinates = feature?.geometry?.coordinates;
      const geometryType = feature?.geometry?.type;
      if (geometryType === "LineString" && Array.isArray(coordinates)) {
        for (const point of coordinates) {
          if (Array.isArray(point) && point.length === 2) {
            bounds.extend(point);
            hasPoint = true;
          }
        }
      }
    }
    return hasPoint ? bounds : null;
  }

  function fitToFeatureCollection(featureCollection, duration = 500) {
    const map = mapInstanceRef.current;
    if (!map) return;
    const bounds = featureBounds(featureCollection);
    if (!bounds) return;
    map.fitBounds(bounds, { padding: 40, maxZoom: 14, duration });
  }

  function formatPopupHtml(feature) {
    const props = feature?.properties || {};
    if ("delta_flow_vph" in props || "delta_delay_s" in props) {
      return `
        <strong>Edge ${props.edge_id || "n/a"}</strong><br/>
        dFlow: ${(props.delta_flow_vph ?? 0).toFixed(1)} vph<br/>
        dQueue: ${(props.delta_queue_veh ?? 0).toFixed(1)} veh<br/>
        dDelay: ${(props.delta_delay_s ?? 0).toFixed(1)} s
      `;
    }
    return `
      <strong>Edge ${props.edge_id || "n/a"}</strong><br/>
      flow: ${(props.flow_vph ?? 0).toFixed(1)} vph<br/>
      queue: ${(props.queue_veh ?? 0).toFixed(1)} veh<br/>
      delay: ${(props.delay_s ?? 0).toFixed(1)} s<br/>
      v/c: ${(props.v_over_c ?? 0).toFixed(2)}
    `;
  }

  useEffect(() => {
    if (mapFallback) return;
    if (!mapRef.current || mapInstanceRef.current) return;

    const map = new maplibregl.Map({
      container: mapRef.current,
      style: localMapStyle,
      center: [2.35, 48.85],
      zoom: 11,
    });
    const fallbackTimer = window.setTimeout(() => {
      setMapFallback(true);
      setMapReady(true);
      setError((previous) => previous || "MapLibre unavailable; using fallback view.");
    }, 4000);

    const initLayers = () => {
      if (map.getSource("edges")) {
        window.clearTimeout(fallbackTimer);
        setMapFallback(false);
        setMapReady(true);
        return true;
      }
      map.addSource("edges", {
        type: "geojson",
        data: emptyFeatureCollection,
      });
      map.addLayer({
        id: "edges-line",
        type: "line",
        source: "edges",
        paint: {
          "line-width": 3,
          "line-color": [
            "interpolate",
            ["linear"],
            ["get", "v_over_c"],
            0,
            "#27ae60",
            0.8,
            "#f39c12",
            1.2,
            "#c0392b",
          ],
        },
      });
      map.addLayer({
        id: "edges-selected",
        type: "line",
        source: "edges",
        layout: { visibility: "none" },
        paint: {
          "line-width": 6,
          "line-color": "#0ea5e9",
          "line-opacity": 0.95,
        },
        filter: ["==", ["get", "edge_id"], ""],
      });

      map.on("click", "edges-line", (event) => {
        const feature = event.features?.[0];
        if (!feature) return;
        const edgeId = String(feature?.properties?.edge_id || "");
        const activeSelectionMode = selectionModeRef.current;
        const anchorEdgeId = pathSelectionStartEdgeIdRef.current;
        if (edgeId && activeSelectionMode === "path_between") {
          if (!anchorEdgeId) {
            pathSelectionStartEdgeIdRef.current = edgeId;
            setPathSelectionStartEdgeId(edgeId);
            setSelectedEdgeIds((previous) => (previous.includes(edgeId) ? previous : [...previous, edgeId]));
          } else {
            const corridor = shortestPathEdges(
              currentFeaturesRef.current,
              anchorEdgeId,
              edgeId
            );
            if (corridor.length > 0) {
              setSelectedEdgeIds((previous) => Array.from(new Set([...previous, ...corridor])));
              setError("");
            } else {
              setError("No connected corridor found between selected segments in current view.");
            }
            pathSelectionStartEdgeIdRef.current = "";
            setPathSelectionStartEdgeId("");
          }
        } else if (edgeId) {
          setSelectedEdgeIds((previous) =>
            previous.includes(edgeId)
              ? previous.filter((current) => current !== edgeId)
              : [...previous, edgeId]
          );
        }
        const lngLat = event.lngLat;
        if (popupRef.current) popupRef.current.remove();
        popupRef.current = new maplibregl.Popup({ closeButton: true, closeOnClick: false })
          .setLngLat(lngLat)
          .setHTML(formatPopupHtml(feature))
          .addTo(map);
      });

      map.on("mouseenter", "edges-line", () => {
        map.getCanvas().style.cursor = "pointer";
      });
      map.on("mousemove", "edges-line", (event) => {
        const feature = event.features?.[0];
        if (!feature) return;
        if (hoverPopupRef.current) hoverPopupRef.current.remove();
        hoverPopupRef.current = new maplibregl.Popup({
          closeButton: false,
          closeOnClick: false,
          className: "hover-popup",
          offset: 12,
        })
          .setLngLat(event.lngLat)
          .setHTML(formatPopupHtml(feature))
          .addTo(map);
      });
      map.on("mouseleave", "edges-line", () => {
        map.getCanvas().style.cursor = "";
        if (hoverPopupRef.current) {
          hoverPopupRef.current.remove();
          hoverPopupRef.current = null;
        }
      });
      window.clearTimeout(fallbackTimer);
      setMapFallback(false);
      setMapReady(true);
      return true;
    };

    const bootstrapMap = () => {
      try {
        if (!map.getStyle() || !map.isStyleLoaded()) return;
        if (initLayers()) map.off("styledata", bootstrapMap);
      } catch {
        // style can be transiently unavailable during initialization; wait for next styledata.
      }
    };

    map.on("styledata", bootstrapMap);
    bootstrapMap();
    map.on("error", () => {
      setError("Map failed to load style.");
      setMapFallback(true);
      setMapReady(true);
    });

    mapInstanceRef.current = map;
    return () => {
      window.clearTimeout(fallbackTimer);
      setMapReady(false);
      map.off("styledata", bootstrapMap);
      if (popupRef.current) popupRef.current.remove();
      if (hoverPopupRef.current) hoverPopupRef.current.remove();
      popupRef.current = null;
      hoverPopupRef.current = null;
      mapInstanceRef.current = null;
      map.remove();
    };
  }, []);

  function applyLayerStyle(mode) {
    const map = mapInstanceRef.current;
    if (!map) return;

    let hasLayer = false;
    try {
      hasLayer = Boolean(map.getLayer("edges-line"));
    } catch {
      return;
    }
    if (!hasLayer) return;

    if (mode === "diff") {
      map.setPaintProperty("edges-line", "line-color", [
        "interpolate",
        ["linear"],
        ["get", "delta_delay_s"],
        -200,
        "#2166ac",
        0,
        "#f7f7f7",
        200,
        "#b2182b",
      ]);
      return;
    }
    map.setPaintProperty("edges-line", "line-color", [
      "interpolate",
      ["linear"],
      ["get", "v_over_c"],
      0,
      "#27ae60",
      0.8,
      "#f39c12",
      1.2,
      "#c0392b",
    ]);
  }

  function applySelectionStyle(edgeIds) {
    const map = mapInstanceRef.current;
    if (!map) return;
    if (!map.getLayer("edges-selected")) return;
    const ids = Array.isArray(edgeIds) ? edgeIds : [];
    const hasSelection = ids.length > 0;
    map.setLayoutProperty("edges-selected", "visibility", hasSelection ? "visible" : "none");
    map.setFilter("edges-selected", ["in", ["get", "edge_id"], ["literal", ids]]);
  }

  async function fetchFeatureCollection() {
    const bust = `&_ts=${Date.now()}`;
    if (viewMode === "baseline") {
      if (!baselineRunId) return emptyFeatureCollection;
      const response = await fetch(`${apiBase}/runs/${baselineRunId}/edges?time_bin=${timeBin}${bust}`, {
        cache: "no-store",
      });
      if (!response.ok) return emptyFeatureCollection;
      return response.json();
    }
    if (viewMode === "scenario") {
      if (!scenarioRunId) return emptyFeatureCollection;
      const response = await fetch(`${apiBase}/runs/${scenarioRunId}/edges?time_bin=${timeBin}${bust}`, {
        cache: "no-store",
      });
      if (!response.ok) return emptyFeatureCollection;
      return response.json();
    }
    if (!baselineRunId || !scenarioRunId) return emptyFeatureCollection;
    const response = await fetch(
      `${apiBase}/diff/edges?run_before=${baselineRunId}&run_after=${scenarioRunId}&time_bin=${timeBin}${bust}`,
      { cache: "no-store" }
    );
    if (!response.ok) return emptyFeatureCollection;
    return response.json();
  }

  useEffect(() => {
    let cancelled = false;
    if (!mapReady) return undefined;
    if (mapInstanceRef.current && !mapFallback) {
      applyLayerStyle(viewMode);
      applySelectionStyle(selectedEdgeIds);
    }
    fetchFeatureCollection()
      .then((data) => {
        if (cancelled) return;
        const map = mapInstanceRef.current;
        if (map && !mapFallback) {
          const source = map.getSource("edges");
          if (source) source.setData(data);
        }
        lastFeatureCollectionRef.current = data;
        setCurrentFeatureCollection(data);
        setMapFeatureCount(Array.isArray(data?.features) ? data.features.length : 0);
        setError((previous) => (previous === "Failed to load map data." ? "" : previous));

        const autoFitKey = `${viewMode}-${baselineRunId}-${scenarioRunId}`;
        if (autoFitEnabled && autoFitKeyRef.current !== autoFitKey) {
          fitToFeatureCollection(data, 500);
          autoFitKeyRef.current = autoFitKey;
        }
      })
      .catch(() => {
        if (!cancelled) setError("Failed to load map data.");
      });
    return () => {
      cancelled = true;
    };
  }, [
    autoFitEnabled,
    baselineRunId,
    mapFallback,
    mapReady,
    scenarioRunId,
    selectedEdgeIds,
    statusRefreshTick,
    timeBin,
    viewMode,
  ]);

  useEffect(() => {
    syncSingleSelectionToModifyPatch(selectedEdgeIds, currentFeatureCollection?.features || []);
  }, [currentFeatureCollection, selectedEdgeIds]);

  const fallbackPaths = useMemo(() => {
    const features = currentFeatureCollection?.features || [];
    const lines = [];
    let minLon = Infinity;
    let minLat = Infinity;
    let maxLon = -Infinity;
    let maxLat = -Infinity;

    for (const feature of features) {
      if (feature?.geometry?.type !== "LineString") continue;
      const coords = feature.geometry.coordinates || [];
      if (coords.length < 2) continue;
      lines.push(coords);
      for (const [lon, lat] of coords) {
        if (lon < minLon) minLon = lon;
        if (lon > maxLon) maxLon = lon;
        if (lat < minLat) minLat = lat;
        if (lat > maxLat) maxLat = lat;
      }
    }

    if (lines.length === 0) return [];
    const width = Math.max(1e-6, maxLon - minLon);
    const height = Math.max(1e-6, maxLat - minLat);

    return lines.map((coords) => {
      const points = coords
        .map(([lon, lat], index) => {
          const x = ((lon - minLon) / width) * 1000;
          const y = 1000 - ((lat - minLat) / height) * 1000;
          return `${index === 0 ? "M" : "L"} ${x.toFixed(2)} ${y.toFixed(2)}`;
        })
        .join(" ");
      return points;
    });
  }, [currentFeatureCollection]);

  const effectiveMaxTimeBin = useMemo(() => {
    const fallback = Math.max(0, expectedBins - 1);
    const baselineMax = baselineRunId ? runBins[baselineRunId]?.max_time_bin : null;
    const scenarioMax = scenarioRunId ? runBins[scenarioRunId]?.max_time_bin : null;

    if (viewMode === "baseline") return baselineMax ?? fallback;
    if (viewMode === "scenario") return scenarioMax ?? fallback;
    if (baselineMax === null || scenarioMax === null) return fallback;
    return Math.max(0, Math.min(baselineMax, scenarioMax));
  }, [baselineRunId, expectedBins, runBins, scenarioRunId, viewMode]);

  useEffect(() => {
    setTimeBin((prev) => Math.min(prev, effectiveMaxTimeBin));
  }, [effectiveMaxTimeBin]);

  useEffect(() => {
    const ids = [baselineRunId, scenarioRunId].filter(Boolean);
    if (ids.length === 0) return undefined;
    const fetchStatuses = async () => {
      const next = {};
      const nextBins = {};
      await Promise.all(
        ids.map(async (runId) => {
          const response = await fetch(`${apiBase}/runs/${runId}?_ts=${Date.now()}`, {
            cache: "no-store",
          });
          if (!response.ok) return;
          const data = await response.json();
          next[runId] = data;

          const binsResponse = await fetch(`${apiBase}/runs/${runId}/bins?_ts=${Date.now()}`, {
            cache: "no-store",
          });
          if (binsResponse.ok) {
            nextBins[runId] = await binsResponse.json();
          }
        })
      );
      setRunStatuses((prev) => ({ ...prev, ...next }));
      setRunBins((prev) => ({ ...prev, ...nextBins }));
      const active = Object.values(next).some(
        (status) => status.status === "QUEUED" || status.status === "RUNNING"
      );
      if (!active) setIsRunning(false);
      if (active || wasAnyRunActiveRef.current !== active) {
        setStatusRefreshTick((prev) => prev + 1);
      }
      wasAnyRunActiveRef.current = active;
      return active;
    };

    let stopped = false;
    let intervalId = null;
    const bootstrapPolling = async () => {
      const active = await fetchStatuses();
      if (stopped || !active) return;
      intervalId = window.setInterval(async () => {
        const stillActive = await fetchStatuses();
        if (!stillActive && intervalId) {
          window.clearInterval(intervalId);
          intervalId = null;
        }
      }, 2000);
    };

    bootstrapPolling().catch(() => {});
    return () => {
      stopped = true;
      if (intervalId) window.clearInterval(intervalId);
    };
  }, [baselineRunId, scenarioRunId]);

  const trackedStatuses = useMemo(
    () => [baselineRunId, scenarioRunId].filter(Boolean).map((id) => runStatuses[id]).filter(Boolean),
    [baselineRunId, scenarioRunId, runStatuses]
  );
  const hasActiveRun = trackedStatuses.some(
    (status) => status?.status === "QUEUED" || status?.status === "RUNNING"
  );
  const appStateLabel = useMemo(() => {
    if (error) return "ERROR";
    if (isImportingNetwork) return "IMPORTING_NETWORK";
    if (hasActiveRun || isRunning) return "RUNNING_SIMULATION";
    return "IDLE";
  }, [error, hasActiveRun, isImportingNetwork, isRunning]);
  const appStateDetail = useMemo(() => {
    if (appStateLabel === "ERROR") return error || "Unknown error";
    if (appStateLabel === "IMPORTING_NETWORK") return "Importing OSM network";
    if (appStateLabel === "RUNNING_SIMULATION") {
      const baseline = baselineRunId ? runStatuses[baselineRunId] : null;
      const scenario = scenarioRunId ? runStatuses[scenarioRunId] : null;
      const baselineText = baseline ? `${baseline.status} ${Math.round((baseline.progress || 0) * 100)}%` : "n/a";
      const scenarioText = scenario ? `${scenario.status} ${Math.round((scenario.progress || 0) * 100)}%` : "n/a";
      return `baseline: ${baselineText} | scenario: ${scenarioText}`;
    }
    return "Waiting for user action";
  }, [appStateLabel, baselineRunId, error, runStatuses, scenarioRunId]);

  async function createDemand() {
    const profile = buildDemandProfile();
    const payload = {
      origin: [originLon, originLat],
      destination: [destinationLon, destinationLat],
      start_time: effectiveStartIso,
      end_time: effectiveEndIso,
      bin_minutes: binMinutes,
      profile,
    };
    const response = await fetch(`${apiBase}/demands`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!response.ok) throw new Error("Demand creation failed");
    return response.json();
  }

  async function importNetworkFromBbox() {
    setError("");
    setNetworkImportMessage("");

    const minLon = Number(bboxMinLon);
    const minLat = Number(bboxMinLat);
    const maxLon = Number(bboxMaxLon);
    const maxLat = Number(bboxMaxLat);

    if (
      !Number.isFinite(minLon) ||
      !Number.isFinite(minLat) ||
      !Number.isFinite(maxLon) ||
      !Number.isFinite(maxLat)
    ) {
      setError("BBox values must be valid numbers.");
      return;
    }
    if (minLon >= maxLon || minLat >= maxLat) {
      setError("BBox must satisfy min < max for lon and lat.");
      return;
    }

    setIsImportingNetwork(true);
    try {
      const response = await fetch(`${apiBase}/networks/import`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          bbox: [minLon, minLat, maxLon, maxLat],
          clear_existing: networkClearExisting,
        }),
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(body?.detail || "Network import failed");
      }
      setNetworkImportMessage(
        `Network imported (${body.nodes_count ?? 0} nodes, ${body.edges_count ?? 0} edges).`
      );
    } catch (importError) {
      setError(importError.message || "Network import failed");
    } finally {
      setIsImportingNetwork(false);
    }
  }

  async function geocodeAndApplyBbox() {
    setError("");
    setGeocodeMessage("");
    const query = String(addressQuery || "").trim();
    if (!query) {
      setError("Address is required.");
      return;
    }

    const safeRadius = Number(radiusKm);
    if (!Number.isFinite(safeRadius) || safeRadius <= 0) {
      setError("Radius must be > 0 km.");
      return;
    }

    try {
      const response = await fetch(
        `${apiBase}/geocode/autocomplete?q=${encodeURIComponent(query)}&limit=1`
      );
      const body = await response.json().catch(() => ({}));
      if (!response.ok) {
        throw new Error(body?.detail || "Geocoding request failed.");
      }
      const results = Array.isArray(body?.suggestions) ? body.suggestions : [];
      if (results.length === 0) {
        throw new Error("Address not found.");
      }

      const first = results[0];
      const lon = Number(first.lon);
      const lat = Number(first.lat);
      if (!Number.isFinite(lat) || !Number.isFinite(lon)) {
        throw new Error("Invalid geocoding response.");
      }

      const bbox = bboxFromCenterRadius(lon, lat, safeRadius);
      setBboxMinLon(Number(bbox.minLon.toFixed(6)));
      setBboxMinLat(Number(bbox.minLat.toFixed(6)));
      setBboxMaxLon(Number(bbox.maxLon.toFixed(6)));
      setBboxMaxLat(Number(bbox.maxLat.toFixed(6)));
      setGeocodeMessage(
        `Center: ${lon.toFixed(5)}, ${lat.toFixed(5)} | bbox updated (${safeRadius} km).`
      );
    } catch (geocodeError) {
      setError(geocodeError.message || "Geocoding failed.");
    }
  }

  async function createRun(demandId, scenarioId = null) {
    const response = await fetch(`${apiBase}/runs`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ demand_id: demandId, scenario_id: scenarioId }),
    });
    if (!response.ok) throw new Error("Run creation failed");
    return response.json();
  }

  async function createScenarioWithPatches() {
    const scenarioResponse = await fetch(`${apiBase}/scenarios`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: `scenario-${Date.now()}` }),
    });
    if (!scenarioResponse.ok) throw new Error("Scenario creation failed");
    const { scenario_id: scenarioId } = await scenarioResponse.json();

    const patchPayloads = scenarioPatches.map((patch) => buildScenarioPatchPayload(patch));
    for (let index = 0; index < patchPayloads.length; index += 1) {
      const patchPayload = patchPayloads[index];
      const patchResponse = await fetch(`${apiBase}/scenarios/${scenarioId}/patches`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(patchPayload),
      });
      if (!patchResponse.ok) {
        let detail = "unknown error";
        try {
          const body = await patchResponse.json();
          detail = body?.detail || JSON.stringify(body);
        } catch {
          detail = "invalid response body";
        }
        throw new Error(`Scenario patch #${index + 1} failed: ${detail}`);
      }
    }
    return scenarioId;
  }

  async function runSimulation() {
    setError("");
    setIsRunning(true);
    try {
      const demand = await createDemand();
      const baselineRun = await createRun(demand.demand_id, null);
      setBaselineRunId(baselineRun.run_id);
      setViewMode("baseline");

      if (scenarioEnabled) {
        const scenarioId = await createScenarioWithPatches();
        const scenarioRun = await createRun(demand.demand_id, scenarioId);
        setScenarioRunId(scenarioRun.run_id);
      } else {
        setScenarioRunId("");
      }
    } catch (runError) {
      setError(runError.message || "Run failed");
      setIsRunning(false);
    }
  }

  const baselineStatus = baselineRunId ? runStatuses[baselineRunId] : null;
  const scenarioStatus = scenarioRunId ? runStatuses[scenarioRunId] : null;

  function attachExistingBaselineRun() {
    const runId = String(existingBaselineRunId || "").trim();
    if (!runId) {
      setError("Baseline run id is required.");
      return;
    }
    setError("");
    setBaselineRunId(runId);
    setViewMode("baseline");
  }

  function recenterMap() {
    fitToFeatureCollection(lastFeatureCollectionRef.current, 450);
  }

  function startPanelResize(event) {
    resizeStartRef.current = { x: event.clientX, width: panelWidth };
    setIsResizingPanel(true);
  }

  useEffect(() => {
    if (!isResizingPanel) return undefined;

    const onMove = (event) => {
      const delta = event.clientX - resizeStartRef.current.x;
      const maxWidth = Math.max(320, window.innerWidth - 420);
      const nextWidth = Math.max(260, Math.min(maxWidth, resizeStartRef.current.width + delta));
      setPanelWidth(nextWidth);
    };
    const onUp = () => setIsResizingPanel(false);

    document.body.style.cursor = "col-resize";
    document.body.style.userSelect = "none";
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
    return () => {
      document.body.style.cursor = "";
      document.body.style.userSelect = "";
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
  }, [isResizingPanel]);

  return (
    <div className="layout" style={{ "--panel-width": `${panelWidth}px` }}>
      <aside className="panel">
        <h1>Roadflow Engine</h1>
        <p>Create demand, launch baseline/scenario runs, then inspect baseline, scenario or diff.</p>
        <div className="status status-app">
          <div>Application state: {appStateLabel}</div>
          <div>{appStateDetail}</div>
          <div>Map: {mapReady ? (mapFallback ? "fallback mode" : "ready") : "initializing"}</div>
        </div>

        <label htmlFor="existingBaselineRunId">Follow existing baseline run</label>
        <input
          id="existingBaselineRunId"
          type="text"
          placeholder="run_id"
          value={existingBaselineRunId}
          onChange={(e) => setExistingBaselineRunId(e.target.value)}
        />
        <button type="button" className="secondary" onClick={attachExistingBaselineRun}>
          Track this baseline run
        </button>

        <div className="profile-head">
          <label>Network import (bbox)</label>
        </div>
        <label htmlFor="addressQuery">Address</label>
        <input
          id="addressQuery"
          type="text"
          value={addressQuery}
          onChange={(e) => setAddressQuery(e.target.value)}
          list="addressSuggestions"
          placeholder="ex: 10 Downing St, London"
        />
        <datalist id="addressSuggestions">
          {addressSuggestions.map((suggestion) => (
            <option key={`${suggestion.lon}-${suggestion.lat}-${suggestion.label}`} value={suggestion.label} />
          ))}
        </datalist>
        {isLoadingAddressSuggestions ? <div className="info">Searching addresses...</div> : null}
        <div className="grid-2">
          <label htmlFor="radiusKm">Radius km</label>
          <input
            id="radiusKm"
            type="number"
            min="0.1"
            step="0.1"
            value={radiusKm}
            onChange={(e) => setRadiusKm(Number(e.target.value))}
          />
          <label />
          <button type="button" className="secondary" onClick={geocodeAndApplyBbox}>
            Find + apply bbox
          </button>
        </div>
        {geocodeMessage ? <div className="info">{geocodeMessage}</div> : null}
        <div className="grid-2">
          <label htmlFor="bboxMinLon">Min lon</label>
          <input
            id="bboxMinLon"
            type="number"
            step="0.0001"
            value={bboxMinLon}
            onChange={(e) => setBboxMinLon(Number(e.target.value))}
          />
          <label htmlFor="bboxMinLat">Min lat</label>
          <input
            id="bboxMinLat"
            type="number"
            step="0.0001"
            value={bboxMinLat}
            onChange={(e) => setBboxMinLat(Number(e.target.value))}
          />
          <label htmlFor="bboxMaxLon">Max lon</label>
          <input
            id="bboxMaxLon"
            type="number"
            step="0.0001"
            value={bboxMaxLon}
            onChange={(e) => setBboxMaxLon(Number(e.target.value))}
          />
          <label htmlFor="bboxMaxLat">Max lat</label>
          <input
            id="bboxMaxLat"
            type="number"
            step="0.0001"
            value={bboxMaxLat}
            onChange={(e) => setBboxMaxLat(Number(e.target.value))}
          />
        </div>
        <label className="checkbox-row">
          <input
            type="checkbox"
            checked={networkClearExisting}
            onChange={(e) => setNetworkClearExisting(e.target.checked)}
          />
          Clear existing network before import
        </label>
        <button type="button" className="secondary" onClick={importNetworkFromBbox} disabled={isImportingNetwork}>
          {isImportingNetwork ? "Importing network..." : "Import network (bbox)"}
        </button>
        {networkImportMessage ? <div className="info">{networkImportMessage}</div> : null}

        <div className="grid-2">
          <label htmlFor="originLon">Origin lon</label>
          <input
            id="originLon"
            type="number"
            step="0.0001"
            value={originLon}
            onChange={(e) => setOriginLon(Number(e.target.value))}
          />
          <label htmlFor="originLat">Origin lat</label>
          <input
            id="originLat"
            type="number"
            step="0.0001"
            value={originLat}
            onChange={(e) => setOriginLat(Number(e.target.value))}
          />
          <label htmlFor="destinationLon">Dest lon</label>
          <input
            id="destinationLon"
            type="number"
            step="0.0001"
            value={destinationLon}
            onChange={(e) => setDestinationLon(Number(e.target.value))}
          />
          <label htmlFor="destinationLat">Dest lat</label>
          <input
            id="destinationLat"
            type="number"
            step="0.0001"
            value={destinationLat}
            onChange={(e) => setDestinationLat(Number(e.target.value))}
          />
        </div>

        <label htmlFor="startTime">Start (local)</label>
        <input
          id="startTime"
          type="datetime-local"
          value={startTime}
          onChange={(e) => setStartTime(e.target.value)}
        />

        <div className="grid-2">
          <label htmlFor="durationMinutes">Duration min</label>
          <input
            id="durationMinutes"
            type="number"
            min="5"
            step="5"
            value={durationMinutes}
            onChange={(e) => setDurationMinutes(Number(e.target.value))}
          />
          <label htmlFor="binMinutes">Bin min</label>
          <input
            id="binMinutes"
            type="number"
            min="1"
            max="60"
            value={binMinutes}
            onChange={(e) => setBinMinutes(Number(e.target.value))}
          />
        </div>

        <div className="profile-head">
          <label>Demand profile (minutes from start)</label>
          <div className="profile-actions">
            <select value={profilePreset} onChange={(e) => setProfilePreset(e.target.value)}>
              <option value="flat">flat</option>
              <option value="peak_am">peak AM</option>
              <option value="peak_pm">peak PM</option>
            </select>
            <button type="button" className="secondary" onClick={applyProfilePreset}>
              Apply preset
            </button>
            <button type="button" className="secondary" onClick={addProfileRow}>
              + Add row
            </button>
          </div>
        </div>
        <div className="profile-rows">
          {profileRows.map((row) => (
            <div className="profile-row" key={row.id}>
              <input
                type="number"
                min="0"
                value={row.fromMinute}
                onChange={(e) => updateProfileRow(row.id, "fromMinute", e.target.value)}
                title="from minute"
              />
              <input
                type="number"
                min="1"
                value={row.toMinute}
                onChange={(e) => updateProfileRow(row.id, "toMinute", e.target.value)}
                title="to minute"
              />
              <input
                type="number"
                min="0"
                value={row.vehPerHour}
                onChange={(e) => updateProfileRow(row.id, "vehPerHour", e.target.value)}
                title="veh/h"
              />
              <button
                type="button"
                className="danger"
                onClick={() => removeProfileRow(row.id)}
                disabled={profileRows.length === 1}
              >
                x
              </button>
            </div>
          ))}
          <div className="profile-hint">Columns: from_min, to_min, veh_per_hour</div>
        </div>

        <label className="checkbox-row">
          <input
            type="checkbox"
            checked={scenarioEnabled}
            onChange={(e) => setScenarioEnabled(e.target.checked)}
          />
          Enable scenario (MODIFY_EDGE capacity)
        </label>
        {scenarioEnabled ? (
          <div className="profile-hint">
            For MODIFY_EDGE, use an existing edge_id visible in map popups from a baseline run.
          </div>
        ) : null}

        {scenarioEnabled ? (
          <>
            <div className="scenario-patch">
              <div className="profile-hint">Map selection: click edges to toggle selection.</div>
              <div className="profile-hint">Selected segments: {selectedEdgeIds.length}</div>
              <div className="profile-actions">
                <label htmlFor="selectionMode">Selection mode</label>
                <select
                  id="selectionMode"
                  value={selectionMode}
                  onChange={(e) => {
                    const nextMode = e.target.value;
                    setSelectionMode(nextMode);
                    pathSelectionStartEdgeIdRef.current = "";
                    setPathSelectionStartEdgeId("");
                  }}
                >
                  <option value="toggle">toggle single segments</option>
                  <option value="path_between">path between 2 segments</option>
                </select>
              </div>
              {selectionMode === "path_between" ? (
                <div className="profile-hint">
                  {pathSelectionStartEdgeId
                    ? `Path anchor selected: ${pathSelectionStartEdgeId}. Click second segment.`
                    : "Path mode: click first segment, then second segment to auto-select intermediate edges."}
                </div>
              ) : null}
              <div className="scenario-grid">
                <input
                  placeholder="batch capacity_vph"
                  value={batchModifyPatch.capacityVph}
                  onChange={(e) => updateBatchModifyPatch("capacityVph", e.target.value)}
                />
                <input
                  placeholder="batch speed_kph"
                  value={batchModifyPatch.speedKph}
                  onChange={(e) => updateBatchModifyPatch("speedKph", e.target.value)}
                />
                <input
                  placeholder="batch length_km"
                  value={batchModifyPatch.lengthKm}
                  onChange={(e) => updateBatchModifyPatch("lengthKm", e.target.value)}
                />
                <input
                  placeholder="batch source (optional)"
                  value={batchModifyPatch.source}
                  onChange={(e) => updateBatchModifyPatch("source", e.target.value)}
                />
                <input
                  placeholder="batch target (optional)"
                  value={batchModifyPatch.target}
                  onChange={(e) => updateBatchModifyPatch("target", e.target.value)}
                />
              </div>
              <div className="profile-actions">
                <button type="button" className="secondary" onClick={addSelectedEdgesAsModifyPatches}>
                  Add MODIFY_EDGE patches from selection
                </button>
                <button type="button" className="secondary" onClick={() => setSelectedEdgeIds([])}>
                  Clear map selection
                </button>
                <button
                  type="button"
                  className="secondary"
                  onClick={() => {
                    pathSelectionStartEdgeIdRef.current = "";
                    setPathSelectionStartEdgeId("");
                  }}
                >
                  Reset path anchor
                </button>
              </div>
            </div>
            <div className="profile-head">
              <label>Scenario patches</label>
              <div className="profile-actions">
                <button type="button" className="secondary" onClick={() => addScenarioPatch("MODIFY_EDGE")}>
                  + MODIFY_EDGE
                </button>
                <button type="button" className="secondary" onClick={() => addScenarioPatch("ADD_EDGE")}>
                  + ADD_EDGE
                </button>
              </div>
            </div>
            <div className="scenario-patches">
              {scenarioPatches.map((patch) => (
                <div className="scenario-patch" key={patch.id}>
                  <div className="scenario-row">
                    <select
                      value={patch.patchType}
                      onChange={(e) => updateScenarioPatch(patch.id, "patchType", e.target.value)}
                    >
                      <option value="MODIFY_EDGE">MODIFY_EDGE</option>
                      <option value="ADD_EDGE">ADD_EDGE</option>
                    </select>
                    <button
                      type="button"
                      className="danger"
                      onClick={() => removeScenarioPatch(patch.id)}
                      disabled={scenarioPatches.length === 1}
                    >
                      x
                    </button>
                  </div>

                  {patch.patchType === "MODIFY_EDGE" ? (
                    <div className="scenario-grid">
                      <input
                        placeholder="edge_id"
                        value={patch.edgeId}
                        onChange={(e) => updateScenarioPatch(patch.id, "edgeId", e.target.value)}
                      />
                      <input
                        placeholder="capacity_vph"
                        value={patch.capacityVph}
                        onChange={(e) => updateScenarioPatch(patch.id, "capacityVph", e.target.value)}
                      />
                      <input
                        placeholder="speed_kph"
                        value={patch.speedKph}
                        onChange={(e) => updateScenarioPatch(patch.id, "speedKph", e.target.value)}
                      />
                      <input
                        placeholder="length_km"
                        value={patch.lengthKm}
                        onChange={(e) => updateScenarioPatch(patch.id, "lengthKm", e.target.value)}
                      />
                      <input
                        placeholder="source"
                        value={patch.source}
                        onChange={(e) => updateScenarioPatch(patch.id, "source", e.target.value)}
                      />
                      <input
                        placeholder="target"
                        value={patch.target}
                        onChange={(e) => updateScenarioPatch(patch.id, "target", e.target.value)}
                      />
                    </div>
                  ) : (
                    <div className="scenario-grid">
                      <input
                        placeholder="edge_id (optional)"
                        value={patch.edgeId}
                        onChange={(e) => updateScenarioPatch(patch.id, "edgeId", e.target.value)}
                      />
                      <input
                        placeholder="source"
                        value={patch.source}
                        onChange={(e) => updateScenarioPatch(patch.id, "source", e.target.value)}
                      />
                      <input
                        placeholder="target"
                        value={patch.target}
                        onChange={(e) => updateScenarioPatch(patch.id, "target", e.target.value)}
                      />
                      <input
                        placeholder="length_km"
                        value={patch.lengthKm}
                        onChange={(e) => updateScenarioPatch(patch.id, "lengthKm", e.target.value)}
                      />
                      <input
                        placeholder="speed_kph"
                        value={patch.speedKph}
                        onChange={(e) => updateScenarioPatch(patch.id, "speedKph", e.target.value)}
                      />
                      <input
                        placeholder="capacity_vph"
                        value={patch.capacityVph}
                        onChange={(e) => updateScenarioPatch(patch.id, "capacityVph", e.target.value)}
                      />
                      <input
                        placeholder="lanes"
                        value={patch.lanes}
                        onChange={(e) => updateScenarioPatch(patch.id, "lanes", e.target.value)}
                      />
                      <input
                        placeholder="highway"
                        value={patch.highway}
                        onChange={(e) => updateScenarioPatch(patch.id, "highway", e.target.value)}
                      />
                      <input
                        placeholder="from_lon"
                        value={patch.fromLon}
                        onChange={(e) => updateScenarioPatch(patch.id, "fromLon", e.target.value)}
                      />
                      <input
                        placeholder="from_lat"
                        value={patch.fromLat}
                        onChange={(e) => updateScenarioPatch(patch.id, "fromLat", e.target.value)}
                      />
                      <input
                        placeholder="to_lon"
                        value={patch.toLon}
                        onChange={(e) => updateScenarioPatch(patch.id, "toLon", e.target.value)}
                      />
                      <input
                        placeholder="to_lat"
                        value={patch.toLat}
                        onChange={(e) => updateScenarioPatch(patch.id, "toLat", e.target.value)}
                      />
                    </div>
                  )}
                </div>
              ))}
            </div>
          </>
        ) : null}

        <button type="button" onClick={runSimulation} disabled={isRunning}>
          {isRunning ? "Running..." : "Run Baseline + Scenario"}
        </button>

        <div className="status">
          <div>Baseline run: {baselineRunId || "n/a"}</div>
          <div>
            Baseline status:{" "}
            {baselineStatus ? `${baselineStatus.status} (${Math.round((baselineStatus.progress || 0) * 100)}%)` : "n/a"}
          </div>
          <div>Scenario run: {scenarioRunId || "n/a"}</div>
          <div>
            Scenario status:{" "}
            {scenarioStatus ? `${scenarioStatus.status} (${Math.round((scenarioStatus.progress || 0) * 100)}%)` : "n/a"}
          </div>
        </div>

        <label htmlFor="viewMode">View</label>
        <select id="viewMode" value={viewMode} onChange={(e) => setViewMode(e.target.value)}>
          <option value="baseline">baseline</option>
          <option value="scenario" disabled={!scenarioRunId}>
            scenario
          </option>
          <option value="diff" disabled={!baselineRunId || !scenarioRunId}>
            diff
          </option>
        </select>
        <div className="legend">
          {viewMode === "diff" ? (
            <>
              <div className="legend-title">Diff legend (dDelay_s)</div>
              <div className="legend-row">
                <span className="swatch swatch-blue" /> decrease
              </div>
              <div className="legend-row">
                <span className="swatch swatch-neutral" /> no change
              </div>
              <div className="legend-row">
                <span className="swatch swatch-red" /> increase
              </div>
            </>
          ) : (
            <>
              <div className="legend-title">Congestion legend (v/c)</div>
              <div className="legend-row">
                <span className="swatch swatch-green" /> low
              </div>
              <div className="legend-row">
                <span className="swatch swatch-orange" /> medium
              </div>
              <div className="legend-row">
                <span className="swatch swatch-red" /> high
              </div>
            </>
          )}
        </div>
        <button type="button" className="secondary" onClick={recenterMap}>
          Recenter map
        </button>
        <button
          type="button"
          className="secondary"
          onClick={() => {
            setSelectedEdgeIds([]);
            pathSelectionStartEdgeIdRef.current = "";
            setPathSelectionStartEdgeId("");
          }}
        >
          Clear selected edge(s)
        </button>
        <label className="checkbox-row">
          <input
            type="checkbox"
            checked={autoFitEnabled}
            onChange={(e) => setAutoFitEnabled(e.target.checked)}
          />
          Auto-fit map
        </label>

        <label htmlFor="timeBin">Time bin</label>
        <input
          id="timeBin"
          type="range"
          min="0"
          max={effectiveMaxTimeBin}
          value={timeBin}
          onChange={(e) => setTimeBin(Number(e.target.value))}
        />
        <div>Bin: {timeBin} / {effectiveMaxTimeBin}</div>
        {error ? <div className="error">{error}</div> : null}
      </aside>
      <div
        className={`splitter ${isResizingPanel ? "splitter-active" : ""}`}
        onMouseDown={startPanelResize}
        role="separator"
        aria-orientation="vertical"
        aria-label="Resize side panel"
      />
      <main className="map-wrap">
        <div className={`map ${mapFallback ? "map-hidden" : ""}`} ref={mapRef} />
        {mapFallback ? (
          <div className="map-fallback">
            <svg viewBox="0 0 1000 1000" className="map-fallback-svg" preserveAspectRatio="xMidYMid meet">
              {fallbackPaths.map((path, index) => (
                <path key={`fallback-${index}`} d={path} className="map-fallback-line" />
              ))}
            </svg>
          </div>
        ) : null}
        <div className="map-overlay">
          {mapReady ? `Map ready | features: ${mapFeatureCount}` : "Map initializing..."}
          {baselineRunId && mapFeatureCount === 0 ? " | no edge data yet for current view/bin" : ""}
        </div>
      </main>
    </div>
  );
}
