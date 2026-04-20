"use client";

import { useState } from "react";
import { ShieldAlert, ChevronDown, ChevronUp, Loader2 } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { routesApi } from "@/lib/api";
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { riskColour, riskLevelVariant } from "@/lib/utils";
import type { RouteRiskResponse } from "@/types";

const PRESET_ROUTES = [
  { label: "Singapore → Dubai",  ol: 1.29,   oo: 103.85, dl: 25.20, do_: 55.27 },
  { label: "Shanghai → Rotterdam", ol: 31.23, oo: 121.47, dl: 51.92, do_: 4.48 },
  { label: "Port Said → Suez",   ol: 31.25,  oo: 32.31,  dl: 29.97, do_: 32.54 },
  { label: "Aden → Mumbai",      ol: 12.78,  oo: 45.03,  dl: 18.93, do_: 72.83 },
];

interface Coords {
  origin_lat: number; origin_lon: number;
  dest_lat: number;   dest_lon: number;
}

export function RiskPanel() {
  const [coords, setCoords] = useState<Coords | null>(null);
  const [expanded, setExpanded] = useState(true);
  const [form, setForm] = useState({
    origin_lat: "", origin_lon: "",
    dest_lat: "",   dest_lon: "",
  });

  const { data, isFetching, error } = useQuery<RouteRiskResponse>({
    queryKey: ["route-risk", coords],
    queryFn: () => routesApi.getRisk(coords!),
    enabled: coords !== null,
    staleTime: 60_000,
    retry: false,
  });

  function handlePreset(p: (typeof PRESET_ROUTES)[0]) {
    setCoords({
      origin_lat: p.ol, origin_lon: p.oo,
      dest_lat: p.dl,   dest_lon: p.do_,
    });
  }

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setCoords({
      origin_lat: parseFloat(form.origin_lat),
      origin_lon: parseFloat(form.origin_lon),
      dest_lat:   parseFloat(form.dest_lat),
      dest_lon:   parseFloat(form.dest_lon),
    });
  }

  return (
    <Card className="flex flex-col">
      <CardHeader>
        <div className="flex items-center gap-2">
          <ShieldAlert size={14} className="text-accent-red" />
          <CardTitle>Route Risk</CardTitle>
        </div>
        <button
          onClick={() => setExpanded((e) => !e)}
          className="text-slate-500 hover:text-slate-300"
          aria-label="Toggle panel"
        >
          {expanded ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
        </button>
      </CardHeader>

      {expanded && (
        <CardContent className="space-y-3">
          {/* Preset routes */}
          <div>
            <p className="mb-1.5 font-mono text-[10px] uppercase tracking-wider text-slate-600">
              Quick select
            </p>
            <div className="grid grid-cols-2 gap-1">
              {PRESET_ROUTES.map((p) => (
                <button
                  key={p.label}
                  onClick={() => handlePreset(p)}
                  className="rounded border border-surface-600 bg-surface-700 px-2 py-1 text-left font-mono text-[10px] text-slate-400 transition-colors hover:border-accent-blue/40 hover:text-accent-blue"
                >
                  {p.label}
                </button>
              ))}
            </div>
          </div>

          {/* Custom coords form */}
          <form onSubmit={handleSubmit} className="space-y-2">
            <div className="grid grid-cols-2 gap-1.5">
              {(
                [
                  ["origin_lat", "Origin Lat"],
                  ["origin_lon", "Origin Lon"],
                  ["dest_lat",   "Dest Lat"],
                  ["dest_lon",   "Dest Lon"],
                ] as const
              ).map(([key, label]) => (
                <div key={key}>
                  <label className="mb-0.5 block font-mono text-[10px] text-slate-600">
                    {label}
                  </label>
                  <input
                    type="number"
                    step="any"
                    placeholder="0.000"
                    value={form[key]}
                    onChange={(e) =>
                      setForm((f) => ({ ...f, [key]: e.target.value }))
                    }
                    className="w-full rounded border border-surface-600 bg-surface-700 px-2 py-1 font-mono text-[11px] text-slate-300 outline-none focus:border-accent-blue/50"
                  />
                </div>
              ))}
            </div>
            <button
              type="submit"
              disabled={
                isFetching ||
                Object.values(form).some((v) => v === "")
              }
              className="w-full rounded border border-accent-blue/30 bg-accent-blue/10 py-1.5 font-mono text-[11px] text-accent-blue transition-colors hover:bg-accent-blue/20 disabled:opacity-40"
            >
              {isFetching ? (
                <span className="flex items-center justify-center gap-2">
                  <Loader2 size={11} className="animate-spin" /> Scoring…
                </span>
              ) : (
                "Score Route"
              )}
            </button>
          </form>

          {/* Result */}
          {error && (
            <p className="font-mono text-[11px] text-accent-red">
              Error: {(error as Error).message}
            </p>
          )}

          {data && <RiskResult data={data} />}
        </CardContent>
      )}
    </Card>
  );
}

function RiskResult({ data }: { data: RouteRiskResponse }) {
  const score = data.risk_score;
  const pct = score != null ? Math.round(score * 100) : null;

  return (
    <div className="space-y-3 rounded border border-surface-600 bg-surface-900/60 p-3">
      {/* Score + level */}
      <div className="flex items-center justify-between">
        <div>
          <p className="font-mono text-[10px] uppercase tracking-wider text-slate-600">
            Risk Score
          </p>
          <p
            className={`font-mono text-2xl font-bold ${riskColour(score)}`}
          >
            {pct != null ? `${pct}%` : "—"}
          </p>
        </div>
        <Badge variant={riskLevelVariant(data.risk_level)}>
          {data.risk_level}
        </Badge>
      </div>

      {/* Progress bar */}
      {pct != null && (
        <div className="h-1.5 w-full overflow-hidden rounded-full bg-surface-700">
          <div
            className={`h-full rounded-full transition-all ${
              pct < 25 ? "bg-accent-green" :
              pct < 50 ? "bg-accent-amber" :
              pct < 75 ? "bg-orange-400"   : "bg-accent-red"
            }`}
            style={{ width: `${pct}%` }}
          />
        </div>
      )}

      {/* Meta */}
      <div className="grid grid-cols-2 gap-1 font-mono text-[10px] text-slate-500">
        {data.route_length_km != null && (
          <>
            <span className="text-slate-600">Distance</span>
            <span>{Math.round(data.route_length_km).toLocaleString()} km</span>
          </>
        )}
        {data.events_found != null && (
          <>
            <span className="text-slate-600">Events found</span>
            <span>{data.events_found}</span>
          </>
        )}
        {data.confidence != null && (
          <>
            <span className="text-slate-600">Confidence</span>
            <span>{Math.round(data.confidence * 100)}%</span>
          </>
        )}
      </div>

      {/* Recommendation */}
      {data.recommendation && (
        <p className="rounded border border-surface-600 bg-surface-800 p-2 font-mono text-[10px] leading-relaxed text-slate-400">
          {data.recommendation}
        </p>
      )}

      {/* Top factors */}
      {data.factors.length > 0 && (
        <div className="space-y-1">
          <p className="font-mono text-[10px] uppercase tracking-wider text-slate-600">
            Risk Factors
          </p>
          {data.factors.slice(0, 4).map((f, i) => (
            <div
              key={i}
              className="flex items-start justify-between gap-2 rounded border border-surface-700 bg-surface-800 px-2 py-1.5"
            >
              <div className="flex-1">
                <Badge
                  variant={
                    f.type === "conflict" ? "danger" :
                    f.type === "weather"  ? "warning" : "neutral"
                  }
                  className="mb-0.5"
                >
                  {f.type}
                </Badge>
                <p className="mt-0.5 font-mono text-[10px] leading-relaxed text-slate-400 line-clamp-2">
                  {f.description}
                </p>
              </div>
              <span
                className={`shrink-0 font-mono text-xs font-bold ${riskColour(f.severity)}`}
              >
                {Math.round(f.severity * 100)}%
              </span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
