import { create } from "zustand";
import type { PlannedRoute, RoutePlanResponse } from "@/types/route";

interface RouteStore {
  planResult: RoutePlanResponse | null;
  activeRouteId: string | null;
  isPlanning: boolean;
  error: string | null;

  setPlanResult: (result: RoutePlanResponse | null) => void;
  setActiveRouteId: (id: string | null) => void;
  setPlanning: (v: boolean) => void;
  setError: (msg: string | null) => void;
  clearRoutes: () => void;
}

export const useRouteStore = create<RouteStore>((set) => ({
  planResult: null,
  activeRouteId: null,
  isPlanning: false,
  error: null,

  setPlanResult: (result) =>
    set({
      planResult: result,
      // Auto-select first route (highest priority / safest)
      activeRouteId: result?.routes[0]?.id ?? null,
      error: null,
    }),

  setActiveRouteId: (id) => set({ activeRouteId: id }),
  setPlanning: (v) => set({ isPlanning: v }),
  setError: (msg) => set({ error: msg, isPlanning: false }),
  clearRoutes: () => set({ planResult: null, activeRouteId: null, error: null }),
}));
