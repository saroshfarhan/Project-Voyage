"use client";

import { useEffect, useState } from "react";
import { Wifi, WifiOff, Clock } from "lucide-react";
import { useLiveStore } from "@/stores/liveStore";
import { useVessels } from "@/hooks/useVessels";
import { useFlights } from "@/hooks/useFlights";

export function Header() {
  const { wsStatus, messagesReceived, vesselPositions, flightPositions } =
    useLiveStore();
  const { data: vessels = [] } = useVessels();
  const { data: flights = [] } = useFlights();
  const [time, setTime] = useState("");

  useEffect(() => {
    function tick() {
      setTime(
        new Date().toISOString().replace("T", " ").slice(0, 19) + " UTC"
      );
    }
    tick();
    const id = setInterval(tick, 1000);
    return () => clearInterval(id);
  }, []);

  const liveVessels = vesselPositions?.size ?? 0;
  const liveFlights = flightPositions?.size ?? 0;
  const totalVessels = Math.max((vessels ?? []).length, liveVessels);
  const totalFlights = Math.max((flights ?? []).length, liveFlights);

  return (
    <header className="flex h-10 items-center justify-between border-b border-surface-600 bg-surface-900 px-4">
      {/* Left: logo */}
      <div className="flex items-center gap-3">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          src="/logo.svg"
          alt="Project Voyage logo"
          className="h-6 w-6 flex-shrink-0"
          style={{ filter: "drop-shadow(0 0 4px #00d4ff66)" }}
        />
        <span className="font-mono text-sm font-bold uppercase tracking-[0.2em] text-accent-cyan">
          Project Voyage
        </span>
        <span className="hidden font-mono text-[10px] text-slate-600 sm:block">
          Logistics Intelligence Platform
        </span>
      </div>

      {/* Centre: live counters */}
      <div className="flex items-center gap-4">
        <StatChip
          label="Vessels"
          value={totalVessels}
          colour="text-accent-cyan"
          dot="bg-accent-cyan"
          live={liveVessels > 0}
        />
        <StatChip
          label="Flights"
          value={totalFlights}
          colour="text-accent-amber"
          dot="bg-accent-amber"
          live={liveFlights > 0}
        />
        {messagesReceived > 0 && (
          <span className="hidden font-mono text-[10px] text-slate-600 lg:block">
            {messagesReceived.toLocaleString()} live msgs
          </span>
        )}
      </div>

      {/* Right: WS status + clock */}
      <div className="flex items-center gap-3">
        {/* WebSocket indicator */}
        <div className="flex items-center gap-1.5">
          {wsStatus === "connected" ? (
            <>
              <Wifi size={12} className="text-accent-green" />
              <span className="font-mono text-[10px] text-accent-green">LIVE</span>
            </>
          ) : wsStatus === "connecting" ? (
            <>
              <Wifi size={12} className="animate-pulse text-accent-amber" />
              <span className="font-mono text-[10px] text-accent-amber animate-pulse">
                CONNECTING
              </span>
            </>
          ) : (
            <>
              <WifiOff size={12} className="text-slate-600" />
              <span className="font-mono text-[10px] text-slate-600">OFFLINE</span>
            </>
          )}
        </div>

        {/* UTC clock */}
        <div className="flex items-center gap-1.5 border-l border-surface-600 pl-3">
          <Clock size={11} className="text-slate-600" />
          <span className="font-mono text-[11px] text-slate-500">{time}</span>
        </div>
      </div>
    </header>
  );
}

function StatChip({
  label,
  value,
  colour,
  dot,
  live,
}: {
  label: string;
  value: number;
  colour: string;
  dot: string;
  live: boolean;
}) {
  return (
    <div className="flex items-center gap-1.5">
      <span
        className={`h-1.5 w-1.5 rounded-full ${dot} ${live ? "animate-pulse" : "opacity-40"}`}
      />
      <span className={`font-mono text-xs font-semibold ${colour}`}>
        {value.toLocaleString()}
      </span>
      <span className="font-mono text-[10px] text-slate-600">{label}</span>
    </div>
  );
}
