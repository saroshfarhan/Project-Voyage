"use client";

import { create } from "zustand";
import { INITIAL_VIEW_STATE } from "@/lib/constants";
import type { SelectedEntity } from "@/types";

interface MapState {
  viewState: typeof INITIAL_VIEW_STATE;
  setViewState: (vs: Partial<typeof INITIAL_VIEW_STATE>) => void;

  /** Entity clicked on the map */
  selected: SelectedEntity;
  setSelected: (entity: SelectedEntity) => void;

  /** Which layer types are visible */
  showVessels: boolean;
  showFlights: boolean;
  toggleVessels: () => void;
  toggleFlights: () => void;

  /** Show only airborne flights */
  airborneOnly: boolean;
  toggleAirborneOnly: () => void;
}

export const useMapStore = create<MapState>((set) => ({
  viewState: INITIAL_VIEW_STATE,
  setViewState: (vs) =>
    set((s) => ({ viewState: { ...s.viewState, ...vs } })),

  selected: null,
  setSelected: (entity) => set({ selected: entity }),

  showVessels: true,
  showFlights: true,
  toggleVessels: () => set((s) => ({ showVessels: !s.showVessels })),
  toggleFlights: () => set((s) => ({ showFlights: !s.showFlights })),

  airborneOnly: false,
  toggleAirborneOnly: () => set((s) => ({ airborneOnly: !s.airborneOnly })),
}));
