"use client";

import { useQuery } from "@tanstack/react-query";
import { flightApi } from "@/lib/api";
import { REFRESH_FLIGHTS_MS } from "@/lib/constants";

export function useFlights(limit = 500, airborneOnly = false) {
  return useQuery({
    queryKey: ["flights", limit, airborneOnly],
    queryFn: () => flightApi.getLatest(limit, airborneOnly),
    refetchInterval: REFRESH_FLIGHTS_MS,
    staleTime: 30_000,
  });
}
