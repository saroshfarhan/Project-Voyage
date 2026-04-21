"use client";

import { useState } from "react";
import { Ship, Plane, Route } from "lucide-react";

import { Header } from "@/components/layout/Header";
import { StatusBar } from "@/components/layout/StatusBar";
import { VoyageMap } from "@/components/map/VoyageMap";
import { VesselPanel } from "@/components/panels/VesselPanel";
import { FlightPanel } from "@/components/panels/FlightPanel";
import { RiskPanel } from "@/components/panels/RiskPanel";
import { RoutePlannerPanel } from "@/components/panels/RoutePlannerPanel";

// ── Sidebar tab definitions ───────────────────────────────────────────────────

type SidebarTab = "routes" | "vessels" | "flights";

const TABS: {
  id: SidebarTab;
  label: string;
  Icon: React.ElementType;
  activeColour: string;
  activeBorder: string;
}[] = [
  {
    id: "routes",
    label: "Routes",
    Icon: Route,
    activeColour: "text-accent-red",
    activeBorder: "border-b-2 border-accent-red",
  },
  {
    id: "vessels",
    label: "Vessels",
    Icon: Ship,
    activeColour: "text-accent-cyan",
    activeBorder: "border-b-2 border-accent-cyan",
  },
  {
    id: "flights",
    label: "Flights",
    Icon: Plane,
    activeColour: "text-accent-amber",
    activeBorder: "border-b-2 border-accent-amber",
  },
];

// ── Page ─────────────────────────────────────────────────────────────────────

export default function DashboardPage() {
  const [activeTab, setActiveTab] = useState<SidebarTab>("routes");

  return (
    /*
     * Full-viewport column: Header → content row → StatusBar.
     * overflow-hidden prevents any accidental page-level scroll;
     * individual panels handle their own internal overflow.
     */
    <div className="flex h-screen flex-col overflow-hidden">
      {/* ── Top bar ────────────────────────────────────────────── */}
      <Header />

      {/* ── Main content ───────────────────────────────────────── */}
      <div className="flex flex-1 overflow-hidden">
        {/* ── Sidebar ──────────────────────────────────────────── */}
        <aside className="flex w-72 shrink-0 flex-col border-r border-surface-600 bg-surface-800">
          {/* Tab strip */}
          <nav className="flex shrink-0 border-b border-surface-600">
            {TABS.map(({ id, label, Icon, activeColour, activeBorder }) => {
              const isActive = activeTab === id;
              return (
                <button
                  key={id}
                  onClick={() => setActiveTab(id)}
                  className={[
                    "flex flex-1 items-center justify-center gap-1.5 py-2.5",
                    "font-mono text-[11px] uppercase tracking-wider",
                    "transition-colors focus:outline-none",
                    isActive
                      ? `${activeColour} ${activeBorder} bg-surface-700`
                      : "text-slate-600 hover:text-slate-400",
                  ].join(" ")}
                  aria-selected={isActive}
                  role="tab"
                >
                  <Icon size={12} />
                  {label}
                </button>
              );
            })}
          </nav>

          {/* Panel content — fills remaining sidebar height */}
          <div className="flex-1 overflow-hidden" role="tabpanel">
            {activeTab === "routes" && (
              <div className="h-full overflow-y-auto p-3 space-y-3">
                {/* Route Planner — core feature */}
                <RoutePlannerPanel />
                {/* Divider */}
                <div className="flex items-center gap-2">
                  <div className="h-px flex-1 bg-surface-600" />
                  <span className="font-mono text-[8px] uppercase tracking-widest text-slate-700">
                    Risk Intel
                  </span>
                  <div className="h-px flex-1 bg-surface-600" />
                </div>
                {/* Legacy risk/ETA panel */}
                <RiskPanel />
              </div>
            )}
            {activeTab === "vessels" && <VesselPanel />}
            {activeTab === "flights" && <FlightPanel />}
          </div>
        </aside>

        {/* ── Map canvas ───────────────────────────────────────── */}
        <main className="relative flex-1 overflow-hidden">
          <VoyageMap />
        </main>
      </div>

      {/* ── Bottom status bar ──────────────────────────────────── */}
      <StatusBar />
    </div>
  );
}
