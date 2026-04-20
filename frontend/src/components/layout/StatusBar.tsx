"use client";

import { useDataFreshness } from "@/hooks/useDataFreshness";
import { formatAge } from "@/lib/utils";

const SOURCE_LABELS: Record<string, string> = {
  opensky:   "OpenSky",
  openmeteo: "Weather",
  gdelt:     "GDELT",
  hapi:      "HAPI",
  aisstream: "AISstream",
};

const STATUS_COLOURS: Record<string, string> = {
  ok:       "text-accent-green",
  stale:    "text-accent-amber",
  outdated: "text-accent-red",
  unknown:  "text-slate-600",
};

export function StatusBar() {
  const { data } = useDataFreshness();

  if (!data) {
    return (
      <footer className="flex h-7 items-center border-t border-surface-600 bg-surface-900 px-4">
        <span className="font-mono text-[10px] text-slate-600">
          Loading data sources…
        </span>
      </footer>
    );
  }

  return (
    <footer className="flex h-7 items-center gap-6 border-t border-surface-600 bg-surface-900 px-4 overflow-x-auto">
      <span className="shrink-0 font-mono text-[10px] uppercase tracking-wider text-slate-600">
        Data Sources
      </span>
      {Object.entries(data.sources).map(([source, info]) => (
        <div key={source} className="flex shrink-0 items-center gap-1.5">
          <span
            className={`h-1.5 w-1.5 rounded-full ${
              info.status === "ok"
                ? "bg-accent-green"
                : info.status === "stale"
                ? "bg-accent-amber"
                : info.status === "outdated"
                ? "bg-accent-red"
                : "bg-slate-600"
            }`}
          />
          <span className="font-mono text-[10px] text-slate-500">
            {SOURCE_LABELS[source] ?? source}
          </span>
          <span
            className={`font-mono text-[10px] ${STATUS_COLOURS[info.status] ?? "text-slate-600"}`}
          >
            {formatAge(info.age_seconds)}
          </span>
        </div>
      ))}
    </footer>
  );
}
