"use client";

import { useMemo, useCallback } from "react";
import DeckGL from "@deck.gl/react";
import { ScatterplotLayer, PathLayer } from "@deck.gl/layers";
import BaseMap from "react-map-gl/maplibre";
import "maplibre-gl/dist/maplibre-gl.css";

import { useMapStore } from "@/stores/mapStore";
import { useLiveStore } from "@/stores/liveStore";
import { useRouteStore } from "@/stores/routeStore";
import { useVessels } from "@/hooks/useVessels";
import { useFlights } from "@/hooks/useFlights";
import {
  MAP_STYLE,
  VESSEL_COLOUR,
  FLIGHT_COLOUR,
  VESSEL_SELECTED_COLOUR,
} from "@/lib/constants";
import type { VesselPosition, FlightPosition } from "@/types";
import { EntityTooltip } from "./EntityTooltip";

export function VoyageMap() {
  const {
    viewState,
    setViewState,
    selected,
    setSelected,
    showVessels,
    showFlights,
    airborneOnly,
  } = useMapStore();

  const { vesselPositions: liveVessels, flightPositions: liveFlights } =
    useLiveStore();

  const { planResult, activeRouteId } = useRouteStore();

  const { data: restVessels = [] } = useVessels();
  const { data: restFlights = [] } = useFlights(500, airborneOnly);

  /**
   * Merge REST snapshot with live WebSocket updates.
   * Live positions override REST data for matching entities.
   */
  const vessels = useMemo<VesselPosition[]>(() => {
    if (liveVessels.size === 0) return restVessels ?? [];
    const map = new Map(restVessels.map((v) => [v.mmsi, v]));
    for (const [mmsi, live] of liveVessels) {
      const existing = map.get(mmsi);
      if (existing) {
        map.set(mmsi, {
          ...existing,
          latitude: live.lat,
          longitude: live.lon,
          speed: live.speed ?? existing.speed,
          heading: live.heading ?? existing.heading,
          timestamp: live.ts,
        });
      }
    }
    return Array.from(map.values());
  }, [restVessels, liveVessels]);

  const flights = useMemo<FlightPosition[]>(() => {
    if (liveFlights.size === 0) return restFlights ?? [];
    const map = new Map(restFlights.map((f) => [f.icao24, f]));
    for (const [icao24, live] of liveFlights) {
      const existing = map.get(icao24);
      if (existing) {
        map.set(icao24, {
          ...existing,
          latitude: live.lat,
          longitude: live.lon,
          velocity: live.speed ?? existing.velocity,
          heading: live.heading ?? existing.heading,
          timestamp: live.ts,
        });
      }
    }
    return Array.from(map.values());
  }, [restFlights, liveFlights]);

  const selectedMmsi =
    selected?.kind === "vessel" ? selected.data.mmsi : null;

  // ── Hex colour → [r,g,b] ────────────────────────────────────────────────────
  function hexRgb(hex: string): [number, number, number] {
    const h = hex.replace("#", "");
    return [
      parseInt(h.slice(0, 2), 16),
      parseInt(h.slice(2, 4), 16),
      parseInt(h.slice(4, 6), 16),
    ];
  }

  const layers = useMemo(
    () => [
      // ── Planned route paths ──────────────────────────────────────────────
      ...(planResult?.routes ?? []).map((route) => {
        const [r, g, b] = hexRgb(route.colour);
        const isActive  = route.id === activeRouteId;
        return new PathLayer({
          id:   `route-${route.id}`,
          data: [route],
          getPath:  (d) => (d as typeof route).waypoints,
          getColor: () => [r, g, b, isActive ? 230 : 80] as [number, number, number, number],
          getWidth: isActive ? 5 : 2,
          widthMinPixels: isActive ? 3 : 1.5,
          widthMaxPixels: isActive ? 7 : 4,
          pickable: false,
          jointRounded: true,
          capRounded: true,
          // Dash pattern for non-active routes
          getDashArray: isActive ? [0, 0] : [8, 4],
          dashJustified: true,
          extensions: [],
          updateTriggers: { getColor: activeRouteId, getWidth: activeRouteId },
        });
      }),

      // ── Origin / destination markers ────────────────────────────────────
      ...(planResult ? [
        new ScatterplotLayer({
          id: "route-endpoints",
          data: [
            { pos: planResult.origin_coords,      colour: [34, 197, 94]  as [number,number,number] },  // green
            { pos: planResult.destination_coords, colour: [239, 68, 68]  as [number,number,number] },  // red
          ],
          getPosition: (d) => (d as { pos: [number, number] }).pos,
          getFillColor: (d) => (d as { colour: [number,number,number] }).colour,
          getRadius: 14,
          radiusMinPixels: 6,
          radiusMaxPixels: 16,
          pickable: false,
          stroked: true,
          getLineColor: [255, 255, 255, 180],
          lineWidthMinPixels: 2,
        }),
      ] : []),

      showVessels &&
        new ScatterplotLayer<VesselPosition>({
          id: "vessels",
          data: vessels,
          getPosition: (d) => [d.longitude, d.latitude],
          getRadius: (d) =>
            d.mmsi === selectedMmsi ? 9 : 5,
          getFillColor: (d) =>
            d.mmsi === selectedMmsi ? VESSEL_SELECTED_COLOUR : VESSEL_COLOUR,
          radiusMinPixels: 3,
          radiusMaxPixels: 14,
          pickable: true,
          autoHighlight: true,
          highlightColor: [0, 255, 150, 180],
          updateTriggers: {
            getRadius: selectedMmsi,
            getFillColor: selectedMmsi,
          },
          onClick: ({ object }) => {
            if (object) setSelected({ kind: "vessel", data: object });
          },
        }),

      showFlights &&
        new ScatterplotLayer<FlightPosition>({
          id: "flights",
          data: flights,
          getPosition: (d) => [d.longitude, d.latitude],
          getRadius: 4,
          getFillColor: FLIGHT_COLOUR,
          radiusMinPixels: 2,
          radiusMaxPixels: 8,
          pickable: true,
          autoHighlight: true,
          highlightColor: [255, 200, 50, 200],
          onClick: ({ object }) => {
            if (object) setSelected({ kind: "flight", data: object });
          },
        }),
    ].filter(Boolean),
    [vessels, flights, showVessels, showFlights, selectedMmsi, setSelected,
     planResult, activeRouteId]
  );

  const handleMapClick = useCallback(
    ({ object }: { object?: unknown }) => {
      if (!object) setSelected(null);
    },
    [setSelected]
  );

  return (
    <div className="relative h-full w-full">
      <DeckGL
        viewState={viewState}
        onViewStateChange={({ viewState: vs }) =>
          setViewState(vs as typeof viewState)
        }
        controller
        layers={layers}
        onClick={handleMapClick}
        getTooltip={({ object }) => {
          if (!object) return null;
          const v = object as VesselPosition;
          if (v.mmsi) return v.vessel_name || v.mmsi;
          const f = object as FlightPosition;
          if (f.icao24) return f.callsign || f.icao24;
          return null;
        }}
      >
        <BaseMap mapStyle={MAP_STYLE} />
      </DeckGL>

      {/* Click-away deselect */}
      {selected && (
        <button
          className="absolute inset-0 z-0"
          onClick={() => setSelected(null)}
          aria-label="Deselect entity"
          tabIndex={-1}
        />
      )}

      {/* Entity detail tooltip */}
      {selected && (
        <div className="absolute bottom-6 left-1/2 z-10 -translate-x-1/2">
          <EntityTooltip entity={selected} onClose={() => setSelected(null)} />
        </div>
      )}

      {/* Layer toggle buttons */}
      <LayerToggles />

      {/* Vessel / flight count chips */}
      <MapCounters vesselCount={vessels?.length ?? 0} flightCount={flights?.length ?? 0} />
    </div>
  );
}

// ── Inline sub-components ─────────────────────────────────────────────────────

function LayerToggles() {
  const { showVessels, showFlights, toggleVessels, toggleFlights } =
    useMapStore();

  return (
    <div className="absolute right-3 top-3 z-10 flex flex-col gap-1.5">
      <button
        onClick={toggleVessels}
        className={`flex items-center gap-2 rounded border px-2 py-1 text-[11px] font-mono transition-all ${
          showVessels
            ? "border-accent-cyan/40 bg-surface-800/90 text-accent-cyan"
            : "border-slate-600/40 bg-surface-900/80 text-slate-500"
        }`}
      >
        <span className="h-2 w-2 rounded-full bg-current" />
        VESSELS
      </button>
      <button
        onClick={toggleFlights}
        className={`flex items-center gap-2 rounded border px-2 py-1 text-[11px] font-mono transition-all ${
          showFlights
            ? "border-accent-amber/40 bg-surface-800/90 text-accent-amber"
            : "border-slate-600/40 bg-surface-900/80 text-slate-500"
        }`}
      >
        <span className="h-2 w-2 rounded-full bg-current" />
        FLIGHTS
      </button>
    </div>
  );
}

function MapCounters({
  vesselCount = 0,
  flightCount = 0,
}: {
  vesselCount?: number;
  flightCount?: number;
}) {
  return (
    <div className="absolute bottom-3 right-3 z-10 flex gap-2">
      <div className="rounded border border-accent-cyan/20 bg-surface-900/80 px-2 py-1 font-mono text-[11px] text-accent-cyan backdrop-blur">
        {vesselCount.toLocaleString()} vessels
      </div>
      <div className="rounded border border-accent-amber/20 bg-surface-900/80 px-2 py-1 font-mono text-[11px] text-accent-amber backdrop-blur">
        {flightCount.toLocaleString()} flights
      </div>
    </div>
  );
}
