"use client";

import { useQuery } from "@tanstack/react-query";
import { vesselApi } from "@/lib/api";
import { REFRESH_VESSELS_MS } from "@/lib/constants";

export function useVessels(limit = 2000) {
  return useQuery({
    queryKey: ["vessels", limit],
    queryFn: () => vesselApi.getLatest(limit),
    refetchInterval: REFRESH_VESSELS_MS,
    staleTime: 15_000,
  });
}

export function useVesselTrack(mmsi: string | null, hours = 24) {
  return useQuery({
    queryKey: ["vessel-track", mmsi, hours],
    queryFn: () => vesselApi.getTrack(mmsi!, hours),
    enabled: mmsi != null,
    staleTime: 30_000,
  });
}
