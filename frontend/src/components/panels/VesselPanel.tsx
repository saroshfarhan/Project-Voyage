"use client";

import { useState } from "react";
import { Ship, Search } from "lucide-react";
import { useVessels } from "@/hooks/useVessels";
import { useMapStore } from "@/stores/mapStore";
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/card";
import { formatSpeed, formatHeading } from "@/lib/utils";
import type { VesselPosition } from "@/types";

export function VesselPanel() {
  const { data: vessels = [], isLoading } = useVessels();
  const { selected, setSelected, setViewState } = useMapStore();
  const [search, setSearch] = useState("");

  const filtered = (vessels ?? []).filter((v) => {
    if (!search) return true;
    const q = search.toLowerCase();
    return (
      v.mmsi.includes(q) ||
      v.vessel_name?.toLowerCase().includes(q) ||
      v.destination?.toLowerCase().includes(q)
    );
  });

  const selectedMmsi = selected?.kind === "vessel" ? selected.data.mmsi : null;

  function handleClick(v: VesselPosition) {
    setSelected({ kind: "vessel", data: v });
    setViewState({ longitude: v.longitude, latitude: v.latitude, zoom: 7 });
  }

  return (
    <Card className="flex h-full flex-col">
      <CardHeader>
        <div className="flex items-center gap-2">
          <Ship size={14} className="text-accent-cyan" />
          <CardTitle>Vessels</CardTitle>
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
            placeholder="MMSI, name, dest…"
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
            <span className="font-mono text-[11px] text-slate-500 animate-pulse">
              Loading…
            </span>
          </div>
        ) : filtered.length === 0 ? (
          <div className="flex h-20 items-center justify-center">
            <span className="font-mono text-[11px] text-slate-600">No vessels</span>
          </div>
        ) : (
          <ul>
            {filtered.slice(0, 200).map((v) => (
              <li key={v.mmsi}>
                <button
                  onClick={() => handleClick(v)}
                  className={`w-full border-b border-surface-700 px-3 py-2 text-left transition-colors hover:bg-surface-700 ${
                    v.mmsi === selectedMmsi ? "bg-accent-cyan/10 border-l-2 border-l-accent-cyan" : ""
                  }`}
                >
                  <div className="flex items-center justify-between">
                    <span className="font-mono text-[11px] font-medium text-slate-200 truncate max-w-[130px]">
                      {v.vessel_name ?? v.mmsi}
                    </span>
                    <span className="font-mono text-[10px] text-accent-cyan">
                      {formatSpeed(v.speed)}
                    </span>
                  </div>
                  <div className="mt-0.5 flex items-center gap-2">
                    <span className="font-mono text-[10px] text-slate-500">
                      {v.mmsi}
                    </span>
                    {v.destination && (
                      <span className="font-mono text-[10px] text-slate-500">
                        → {v.destination}
                      </span>
                    )}
                    {v.heading != null && (
                      <span className="ml-auto font-mono text-[10px] text-slate-600">
                        {formatHeading(v.heading)}
                      </span>
                    )}
                  </div>
                </button>
              </li>
            ))}
            {filtered.length > 200 && (
              <li className="px-3 py-2 text-center font-mono text-[10px] text-slate-600">
                + {filtered.length - 200} more — refine search to narrow
              </li>
            )}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}
