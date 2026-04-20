"use client";

import { create } from "zustand";
import type { LivePositionMessage } from "@/types";

/** Maximum number of live positions to keep in memory */
const MAX_POSITIONS = 2000;

interface LiveState {
  /** Latest position per entity, keyed by mmsi or icao24 */
  vesselPositions: Map<string, LivePositionMessage>;
  flightPositions: Map<string, LivePositionMessage>;

  /** WebSocket connection status */
  wsStatus: "connecting" | "connected" | "disconnected" | "error";
  setWsStatus: (s: LiveState["wsStatus"]) => void;

  /** Total messages received this session */
  messagesReceived: number;

  /** Handle an incoming live message */
  upsertPosition: (msg: LivePositionMessage) => void;

  /** Clear all live data */
  clear: () => void;
}

export const useLiveStore = create<LiveState>((set) => ({
  vesselPositions: new Map(),
  flightPositions: new Map(),
  wsStatus: "disconnected",
  messagesReceived: 0,

  setWsStatus: (wsStatus) => set({ wsStatus }),

  upsertPosition: (msg) =>
    set((state) => {
      if (msg.type === "vessel" && msg.mmsi) {
        const next = new Map(state.vesselPositions);
        next.set(msg.mmsi, msg);
        // Evict oldest entries if over limit
        if (next.size > MAX_POSITIONS) {
          const first = next.keys().next().value;
          if (first) next.delete(first);
        }
        return {
          vesselPositions: next,
          messagesReceived: state.messagesReceived + 1,
        };
      }
      if (msg.type === "flight" && msg.icao24) {
        const next = new Map(state.flightPositions);
        next.set(msg.icao24, msg);
        if (next.size > MAX_POSITIONS) {
          const first = next.keys().next().value;
          if (first) next.delete(first);
        }
        return {
          flightPositions: next,
          messagesReceived: state.messagesReceived + 1,
        };
      }
      return state;
    }),

  clear: () =>
    set({
      vesselPositions: new Map(),
      flightPositions: new Map(),
      messagesReceived: 0,
    }),
}));
