"use client";

import { useState } from "react";
import {
  Ship, Plane, AlertTriangle, CheckCircle, ChevronDown,
  ChevronUp, MapPin, Clock, DollarSign, Navigation,
  Loader2, RotateCcw, Zap,
} from "lucide-react";
import { routeApi } from "@/lib/api";
import { useRouteStore } from "@/stores/routeStore";
import type { CargoPriority, PlannedRoute, RouteRiskFactor } from "@/types/route";

// ── Priority config ────────────────────────────────────────────────────────────

const PRIORITY_CONFIG: Record<
  CargoPriority,
  { label: string; colour: string; border: string; bg: string; description: string }
> = {
  high: {
    label: "HIGH",
    colour: "text-red-400",
    border: "border-red-500/60",
    bg: "bg-red-500/10",
    description: "Medicine / Pharma",
  },
  medium: {
    label: "MED",
    colour: "text-accent-amber",
    border: "border-accent-amber/60",
    bg: "bg-accent-amber/10",
    description: "General Cargo",
  },
  low: {
    label: "LOW",
    colour: "text-slate-400",
    border: "border-slate-500/40",
    bg: "bg-slate-700/30",
    description: "Bulk / Economy",
  },
};

const RISK_COLOURS: Record<string, string> = {
  low:      "text-green-400",
  medium:   "text-accent-amber",
  high:     "text-orange-400",
  critical: "text-red-400",
};

const RISK_BAR: Record<string, string> = {
  low:      "bg-green-400",
  medium:   "bg-accent-amber",
  high:     "bg-orange-400",
  critical: "bg-red-400",
};

// ── Route card ─────────────────────────────────────────────────────────────────

function RouteCard({ route, isActive, onSelect }: {
  route: PlannedRoute;
  isActive: boolean;
  onSelect: () => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const riskColour = RISK_COLOURS[route.risk_level] ?? "text-slate-400";
  const riskBar    = RISK_BAR[route.risk_level]    ?? "bg-slate-400";

  const borderColour = isActive
    ? `border-[${route.colour}] shadow-[0_0_8px_${route.colour}40]`
    : "border-surface-600 hover:border-surface-500";

  return (
    <div
      className={[
        "rounded-lg border transition-all duration-200 cursor-pointer",
        isActive
          ? "border-opacity-80 bg-surface-700/60"
          : "border-surface-600 bg-surface-800/60 hover:bg-surface-700/40",
      ].join(" ")}
      style={isActive ? { borderColor: route.colour, boxShadow: `0 0 10px ${route.colour}30` } : {}}
      onClick={onSelect}
    >
      {/* Card header */}
      <div className="flex items-center justify-between p-3">
        <div className="flex items-center gap-2">
          {/* Colour dot */}
          <span
            className="h-2.5 w-2.5 rounded-full flex-shrink-0"
            style={{ backgroundColor: route.colour }}
          />
          <div>
            <div className="flex items-center gap-1.5">
              <span className="font-mono text-xs font-semibold text-slate-200">
                {route.label}
              </span>
              {route.mode === "air" ? (
                <Plane size={10} className="text-purple-400" />
              ) : (
                <Ship size={10} className="text-slate-400" />
              )}
            </div>
            <div className="flex items-center gap-2 mt-0.5">
              <span className="font-mono text-[10px] text-slate-500">
                {route.distance_km.toLocaleString()} km
              </span>
              {route.via.length > 0 && (
                <span className="font-mono text-[9px] text-slate-600 truncate max-w-[110px]">
                  via {route.via[0]}
                </span>
              )}
            </div>
          </div>
        </div>

        {/* Right stats */}
        <div className="flex flex-col items-end gap-0.5">
          <span className="font-mono text-[11px] font-bold text-accent-cyan">
            ${route.cost_usd.toLocaleString()}
          </span>
          <span className="font-mono text-[10px] text-slate-400">
            {route.eta_days}d
          </span>
        </div>
      </div>

      {/* Risk bar */}
      <div className="px-3 pb-2">
        <div className="flex items-center justify-between mb-1">
          <span className="font-mono text-[9px] text-slate-600 uppercase tracking-wider">
            Risk
          </span>
          <span className={`font-mono text-[9px] font-bold uppercase ${riskColour}`}>
            {route.risk_level} {(route.risk_score * 100).toFixed(0)}%
          </span>
        </div>
        <div className="h-1 w-full rounded-full bg-surface-600">
          <div
            className={`h-1 rounded-full transition-all ${riskBar}`}
            style={{ width: `${Math.max(2, route.risk_score * 100)}%` }}
          />
        </div>
      </div>

      {/* Expand toggle */}
      <button
        className="w-full flex items-center justify-between px-3 pb-2 text-slate-600 hover:text-slate-400 transition-colors"
        onClick={(e) => { e.stopPropagation(); setExpanded(!expanded); }}
      >
        <span className="font-mono text-[9px] uppercase tracking-wider">
          {expanded ? "Less" : "Details + Carriers"}
        </span>
        {expanded ? <ChevronUp size={10} /> : <ChevronDown size={10} />}
      </button>

      {/* Expanded details */}
      {expanded && (
        <div className="border-t border-surface-600 px-3 pb-3 pt-2 space-y-3"
             onClick={(e) => e.stopPropagation()}>

          {/* Via points */}
          {route.via.length > 0 && (
            <div>
              <div className="font-mono text-[9px] text-slate-600 uppercase tracking-wider mb-1">
                Routing via
              </div>
              <div className="flex flex-wrap gap-1">
                {route.via.map((v, i) => (
                  <span key={i} className="rounded bg-surface-600 px-1.5 py-0.5
                                           font-mono text-[9px] text-slate-300">
                    {v}
                  </span>
                ))}
              </div>
            </div>
          )}

          {/* Risk factors */}
          <div>
            <div className="font-mono text-[9px] text-slate-600 uppercase tracking-wider mb-1.5">
              Risk Factors
            </div>
            <div className="space-y-1">
              {route.risk_factors.map((f, i) => (
                <RiskFactorRow key={i} factor={f} />
              ))}
            </div>
          </div>

          {/* Carrier quotes */}
          <div>
            <div className="font-mono text-[9px] text-slate-600 uppercase tracking-wider mb-1.5">
              Top Carriers
            </div>
            <div className="space-y-1">
              {route.carriers.map((c, i) => (
                <div key={i}
                     className="flex items-center justify-between rounded
                                bg-surface-700/60 px-2 py-1.5">
                  <div>
                    <span className="font-mono text-[10px] text-slate-300">
                      {c.name}
                    </span>
                    {c.notes && (
                      <span className="ml-1 font-mono text-[8px] text-accent-cyan/70">
                        {c.notes}
                      </span>
                    )}
                  </div>
                  <div className="text-right">
                    <div className="font-mono text-[11px] font-bold text-accent-cyan">
                      ${c.price_usd.toLocaleString()}
                    </div>
                    <div className="font-mono text-[9px] text-slate-500">
                      {c.transit_days}d
                    </div>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function RiskFactorRow({ factor }: { factor: RouteRiskFactor }) {
  const sev = factor.severity;
  const colour = sev >= 0.7 ? "text-red-400" :
                 sev >= 0.4 ? "text-amber-400" :
                 sev < 0.05 ? "text-green-400" : "text-slate-400";
  const Icon = sev < 0.05 ? CheckCircle : AlertTriangle;

  return (
    <div className="flex items-start gap-1.5 text-[9px] font-mono">
      <Icon size={9} className={`mt-0.5 flex-shrink-0 ${colour}`} />
      <span className="text-slate-400 leading-tight">{factor.description}</span>
    </div>
  );
}

// ── Main panel ─────────────────────────────────────────────────────────────────

export function RoutePlannerPanel() {
  const [origin, setOrigin]               = useState("");
  const [destination, setDestination]     = useState("");
  const [priority, setPriority]           = useState<CargoPriority>("medium");
  const [weightTons, setWeightTons]       = useState("10");
  const [description, setDescription]     = useState("");

  const { planResult, activeRouteId, isPlanning, error,
          setPlanResult, setActiveRouteId, setPlanning, setError, clearRoutes } =
    useRouteStore();

  const handlePlan = async () => {
    if (!origin.trim() || !destination.trim()) return;
    setPlanning(true);
    setError(null);
    try {
      const result = await routeApi.plan({
        origin: origin.trim(),
        destination: destination.trim(),
        priority,
        cargo_weight_tons: Math.max(0.01, parseFloat(weightTons) || 10),
        cargo_description: description.trim() || undefined,
      });
      setPlanResult(result);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Route planning failed");
    } finally {
      setPlanning(false);
    }
  };

  const handleClear = () => {
    clearRoutes();
    setOrigin("");
    setDestination("");
  };

  return (
    <div className="space-y-3">
      {/* ── Form ──────────────────────────────────────────────────────────── */}
      <div className="rounded-lg border border-surface-600 bg-surface-800/80 p-3 space-y-2.5">
        <div className="flex items-center gap-2 mb-0.5">
          <Navigation size={11} className="text-accent-cyan" />
          <span className="font-mono text-[11px] font-bold uppercase tracking-[0.15em] text-accent-cyan">
            Route Planner
          </span>
        </div>

        {/* Origin */}
        <div className="space-y-1">
          <label className="font-mono text-[9px] text-slate-500 uppercase tracking-wider">
            Origin
          </label>
          <div className="relative">
            <MapPin size={9} className="absolute left-2 top-1/2 -translate-y-1/2 text-green-400" />
            <input
              value={origin}
              onChange={(e) => setOrigin(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && handlePlan()}
              placeholder="Shanghai, Mumbai, Rotterdam…"
              className="w-full rounded border border-surface-500 bg-surface-700 pl-6 pr-2 py-1.5
                         font-mono text-[11px] text-slate-200 placeholder-slate-600
                         focus:border-accent-cyan/60 focus:outline-none transition-colors"
            />
          </div>
        </div>

        {/* Destination */}
        <div className="space-y-1">
          <label className="font-mono text-[9px] text-slate-500 uppercase tracking-wider">
            Destination
          </label>
          <div className="relative">
            <MapPin size={9} className="absolute left-2 top-1/2 -translate-y-1/2 text-red-400" />
            <input
              value={destination}
              onChange={(e) => setDestination(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && handlePlan()}
              placeholder="New York, Dubai, Singapore…"
              className="w-full rounded border border-surface-500 bg-surface-700 pl-6 pr-2 py-1.5
                         font-mono text-[11px] text-slate-200 placeholder-slate-600
                         focus:border-accent-cyan/60 focus:outline-none transition-colors"
            />
          </div>
        </div>

        {/* Priority */}
        <div className="space-y-1">
          <label className="font-mono text-[9px] text-slate-500 uppercase tracking-wider">
            Cargo Priority
          </label>
          <div className="grid grid-cols-3 gap-1">
            {(["high", "medium", "low"] as CargoPriority[]).map((p) => {
              const cfg = PRIORITY_CONFIG[p];
              const isSelected = priority === p;
              return (
                <button
                  key={p}
                  onClick={() => setPriority(p)}
                  className={[
                    "rounded border py-1.5 font-mono text-[10px] font-bold uppercase transition-all",
                    isSelected
                      ? `${cfg.colour} ${cfg.border} ${cfg.bg}`
                      : "border-surface-500 text-slate-600 hover:text-slate-400 hover:border-surface-400",
                  ].join(" ")}
                >
                  <div>{cfg.label}</div>
                  <div className="text-[8px] font-normal opacity-70 leading-tight">
                    {cfg.description}
                  </div>
                </button>
              );
            })}
          </div>
        </div>

        {/* Weight + Description row */}
        <div className="grid grid-cols-2 gap-2">
          <div className="space-y-1">
            <label className="font-mono text-[9px] text-slate-500 uppercase tracking-wider">
              Weight (tons)
            </label>
            <input
              type="number"
              value={weightTons}
              onChange={(e) => setWeightTons(e.target.value)}
              min="0.01"
              step="1"
              className="w-full rounded border border-surface-500 bg-surface-700 px-2 py-1.5
                         font-mono text-[11px] text-slate-200
                         focus:border-accent-cyan/60 focus:outline-none transition-colors"
            />
          </div>
          <div className="space-y-1">
            <label className="font-mono text-[9px] text-slate-500 uppercase tracking-wider">
              Cargo Type
            </label>
            <input
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Vaccines, electronics…"
              className="w-full rounded border border-surface-500 bg-surface-700 px-2 py-1.5
                         font-mono text-[11px] text-slate-200 placeholder-slate-600
                         focus:border-accent-cyan/60 focus:outline-none transition-colors"
            />
          </div>
        </div>

        {/* Action buttons */}
        <div className="flex gap-2 pt-0.5">
          <button
            onClick={handlePlan}
            disabled={isPlanning || !origin.trim() || !destination.trim()}
            className="flex flex-1 items-center justify-center gap-1.5 rounded border
                       border-accent-cyan/60 bg-accent-cyan/10 py-2
                       font-mono text-[11px] font-bold uppercase tracking-wider text-accent-cyan
                       hover:bg-accent-cyan/20 disabled:cursor-not-allowed
                       disabled:opacity-40 transition-all"
          >
            {isPlanning ? (
              <>
                <Loader2 size={11} className="animate-spin" />
                Planning…
              </>
            ) : (
              <>
                <Zap size={11} />
                Plan Routes
              </>
            )}
          </button>

          {planResult && (
            <button
              onClick={handleClear}
              className="flex items-center gap-1 rounded border border-surface-500
                         px-2.5 py-2 font-mono text-[10px] text-slate-500
                         hover:text-slate-300 hover:border-surface-400 transition-all"
            >
              <RotateCcw size={10} />
            </button>
          )}
        </div>

        {/* Error */}
        {error && (
          <div className="rounded border border-red-500/30 bg-red-500/10 px-2 py-1.5">
            <span className="font-mono text-[10px] text-red-400">{error}</span>
          </div>
        )}
      </div>

      {/* ── Results ────────────────────────────────────────────────────────── */}
      {planResult && (
        <div className="space-y-2">
          {/* Summary header */}
          <div className="flex items-center justify-between">
            <div className="font-mono text-[9px] uppercase tracking-wider text-slate-500">
              {planResult.origin} → {planResult.destination}
            </div>
            <div className="flex gap-1">
              {planResult.data_sources.map((s) => (
                <span key={s}
                      className="rounded bg-surface-700 px-1.5 py-0.5
                                 font-mono text-[8px] text-accent-cyan/60">
                  {s.toUpperCase()}
                </span>
              ))}
            </div>
          </div>

          {/* Route stats summary */}
          <div className="grid grid-cols-3 gap-1.5">
            {planResult.routes.map((route) => (
              <button
                key={route.id}
                onClick={() => setActiveRouteId(route.id)}
                className={[
                  "rounded border p-1.5 text-center transition-all",
                  activeRouteId === route.id
                    ? "bg-surface-700/80"
                    : "border-surface-600 bg-surface-800/40 hover:bg-surface-700/40",
                ].join(" ")}
                style={activeRouteId === route.id
                  ? { borderColor: route.colour }
                  : {}}
              >
                <div className="font-mono text-[8px] text-slate-500 truncate">
                  {route.label}
                </div>
                <div className="font-mono text-[10px] font-bold text-slate-200 mt-0.5">
                  {route.eta_days}d
                </div>
                <div className="font-mono text-[9px] text-accent-cyan">
                  ${(route.cost_usd / 1000).toFixed(0)}k
                </div>
              </button>
            ))}
          </div>

          {/* Route cards */}
          {planResult.routes.map((route) => (
            <RouteCard
              key={route.id}
              route={route}
              isActive={activeRouteId === route.id}
              onSelect={() => setActiveRouteId(route.id)}
            />
          ))}

          {/* Footer note */}
          <p className="font-mono text-[8px] text-slate-700 leading-tight">
            Risk scored against live HAPI, GDELT, USGS &amp; EONET data.
            Costs are indicative market rates.
          </p>
        </div>
      )}
    </div>
  );
}
