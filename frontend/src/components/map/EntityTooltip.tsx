"use client";

import { X } from "lucide-react";
import type { SelectedEntity } from "@/types";
import { formatSpeed, formatHeading, formatAltitude, formatTimestamp } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";

interface Props {
  entity: NonNullable<SelectedEntity>;
  onClose: () => void;
}

export function EntityTooltip({ entity, onClose }: Props) {
  return (
    <div className="min-w-[240px] rounded-lg border border-surface-600 bg-surface-800/95 shadow-2xl backdrop-blur-sm">
      {/* Header */}
      <div className="flex items-center justify-between border-b border-surface-600 px-3 py-2">
        <div className="flex items-center gap-2">
          <span
            className={`h-2 w-2 rounded-full ${
              entity.kind === "vessel" ? "bg-accent-cyan" : "bg-accent-amber"
            }`}
          />
          <span className="font-mono text-xs font-bold uppercase tracking-wider text-slate-200">
            {entity.kind === "vessel"
              ? (entity.data.vessel_name ?? entity.data.mmsi)
              : (entity.data.callsign ?? entity.data.icao24)}
          </span>
        </div>
        <button
          onClick={onClose}
          className="text-slate-500 hover:text-slate-300 transition-colors"
          aria-label="Close"
        >
          <X size={14} />
        </button>
      </div>

      {/* Body */}
      <div className="grid grid-cols-2 gap-x-4 gap-y-1.5 px-3 py-2.5">
        {entity.kind === "vessel" ? (
          <VesselFields v={entity.data} />
        ) : (
          <FlightFields f={entity.data} />
        )}
      </div>

      {/* Footer */}
      <div className="border-t border-surface-600 px-3 py-1.5">
        <span className="font-mono text-[10px] text-slate-500">
          {entity.kind === "vessel"
            ? formatTimestamp(entity.data.timestamp)
            : formatTimestamp(entity.data.timestamp)}
        </span>
      </div>
    </div>
  );
}

function Row({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <>
      <span className="font-mono text-[10px] uppercase tracking-wider text-slate-500">
        {label}
      </span>
      <span className="font-mono text-[11px] text-slate-200">{value}</span>
    </>
  );
}

function VesselFields({ v }: { v: import("@/types").VesselPosition }) {
  return (
    <>
      <Row label="MMSI"    value={v.mmsi} />
      <Row label="Type"    value={v.vessel_type ?? "—"} />
      <Row label="Speed"   value={formatSpeed(v.speed)} />
      <Row label="Heading" value={formatHeading(v.heading)} />
      <Row label="Status"  value={
        v.status
          ? <Badge variant="info">{v.status}</Badge>
          : "—"
      } />
      <Row label="Dest"    value={v.destination ?? "—"} />
      <Row label="Source"  value={v.source} />
    </>
  );
}

function FlightFields({ f }: { f: import("@/types").FlightPosition }) {
  return (
    <>
      <Row label="ICAO24"   value={f.icao24} />
      <Row label="Country"  value={f.origin_country ?? "—"} />
      <Row label="Altitude" value={formatAltitude(f.altitude)} />
      <Row label="Speed"    value={
        f.velocity != null
          ? `${Math.round(f.velocity * 1.944)} kn`
          : "—"
      } />
      <Row label="Heading"  value={formatHeading(f.heading)} />
      <Row label="On Ground" value={
        <Badge variant={f.on_ground ? "warning" : "success"}>
          {f.on_ground ? "YES" : "NO"}
        </Badge>
      } />
    </>
  );
}
