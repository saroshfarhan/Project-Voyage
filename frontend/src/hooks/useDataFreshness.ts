"use client";

import { useQuery } from "@tanstack/react-query";
import { healthApi } from "@/lib/api";
import { REFRESH_FRESHNESS_MS } from "@/lib/constants";

export function useDataFreshness() {
  return useQuery({
    queryKey: ["data-freshness"],
    queryFn: () => healthApi.getFreshness(),
    refetchInterval: REFRESH_FRESHNESS_MS,
    staleTime: 30_000,
  });
}
