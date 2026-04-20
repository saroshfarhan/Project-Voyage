"use client";

import { useState } from "react";
import { Plane, Search } from "lucide-react";
import { useFlights } from "@/hooks/useFlights";
import { useMapStore } from "@/stores/mapStore";
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { formatAltitude } from "@/lib/utils";
import type { FlightPosition } from "@/types";

export function FlightPanel() {
  const { airborneOnly } = useMapStore();
  const { data: flights = [], isLoading } = useFlights(500, airborneOnly);
  const { selected, setSelected, setViewState } = useMapStore();
  const [search, setSearch] = useState("");

  const filtered = (flights ?? []).filter((f) => {
    if (!search) return true;
    const q = search.toLowerCase();
    return (
      f.icao24.toLowerCase().includes(q) ||
      f.callsign?.toLowerCase().includes(q) ||
      f.origin_country?.toLowerCase().includes(q)
    );
  });

  const selectedIcao = selected?.kind === "flight" ? selected.data.icao24 : null;

  function handleClick(f: FlightPosition) {
    setSelected({ kind: "flight", data: f });
    setViewState({ longitude: f.longitude, latitude: f.latitude, zoom: 7 });
  }

  return (
    <Card className="flex h-full flex-col">
      <CardHeader>
        <div className="flex items-center gap-2">
          <Plane size={14} className="text-accent-amber" />
          <CardTitle>Flights</CardTitle>
        </div>
        <span className="font-mono text-[10px] text-slate-500">
          {isLoading ? "…" : filtered.length}
        </span>
      </CardHeader>

      {/* Search */}
      <div className="border-b border-surface-600 px-3 py-2">
        <div className="flex items-center gap-2 rounded border border-surface-600 bg-surface-700 px-2 py-1">
          <Search size={11} className="shrink-0 text-slate-500" />
          <input
            type="text"
            placeholder="ICAO24, callsign, country…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="w-full bg-transparent font-mono text-[11px] text-slate-300 placeholder-slate-600 outline-none"
          />
        </div>
      </div>

      {/* List */}
      <CardContent className="flex-1 overflow-y-auto p-0">
        {isLoading ? (
          <div className="flex h-20 items-center justify-center">
            <span className="font-mono text-[11px] text-slate-500 animate-pulse">Loading…</span>
          </div>
        ) : filtered.length === 0 ? (
          <div className="flex h-20 items-center justify-center">
            <span className="font-mono text-[11px] text-slate-600">No flights</span>
          </div>
        ) : (
          <ul>
            {filtered.slice(0, 200).map((f) => (
              <li key={f.icao24}>
                <button
                  onClick={() => handleClick(f)}
                  className={`w-full border-b border-surface-700 px-3 py-2 text-left transition-colors hover:bg-surface-700 ${
                    f.icao24 === selectedIcao
                      ? "bg-accent-amber/10 border-l-2 border-l-accent-amber"
                      : ""
                  }`}
                >
                  <div className="flex items-center justify-between">
                    <span className="font-mono text-[11px] font-medium text-slate-200">
                      {f.callsign ?? f.icao24}
                    </span>
                    <Badge variant={f.on_ground ? "warning" : "success"}>
                      {f.on_ground ? "GND" : "AIR"}
                    </Badge>
                  </div>
                  <div className="mt-0.5 flex items-center gap-2">
                    <span className="font-mono text-[10px] text-slate-500">
                      {f.origin_country ?? "—"}
                    </span>
                    <span className="ml-auto font-mono text-[10px] text-accent-amber">
                      {formatAltitude(f.altitude)}
                    </span>
                  </div>
                </button>
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}
