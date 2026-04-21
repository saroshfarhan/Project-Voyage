/**
 * Typed API client — thin wrapper around fetch.
 *
 * All requests include the X-API-Key header. The key is read from
 * NEXT_PUBLIC_API_KEY (exposed to browser) which must match the backend's
 * API_KEY setting.
 *
 * Errors surface as typed ApiError instances so callers can inspect
 * status codes without parsing raw Response objects.
 */
import type {
  VesselPosition,
  FlightPosition,
  DataFreshnessResponse,
  RouteRiskResponse,
  RouteETAResponse,
} from "@/types";
import type { RoutePlanRequest, RoutePlanResponse } from "@/types/route";
import { API_URL } from "./constants";

// ── Backend envelope types (match actual JSON shapes) ─────────────────────────

interface VesselsEnvelope  { vessels: VesselPosition[] }
interface FlightsEnvelope  { flights: FlightPosition[]; count: number; as_of: string }

const API_KEY = process.env.NEXT_PUBLIC_API_KEY ?? "changeme";

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    message: string
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, {
    ...init,
    headers: {
      "X-API-Key": API_KEY,
      "Content-Type": "application/json",
      ...init?.headers,
    },
  });

  if (!res.ok) {
    throw new ApiError(res.status, `${res.status} ${res.statusText}`);
  }

  return res.json() as Promise<T>;
}

// ── Vessels ────────────────────────────────────────────────────────────────

export const vesselApi = {
  getLatest: (limit = 500) =>
    request<VesselsEnvelope>(`/api/v1/vessels/?limit=${limit}`)
      .then((r) => r.vessels ?? []),

  getTrack: (mmsi: string, hours = 24) =>
    request<Array<{ timestamp: string; latitude: number; longitude: number; speed: number | null; heading: number | null }>>(
      `/api/v1/vessels/${mmsi}/track?hours=${hours}`
    ),
};

// ── Flights ───────────────────────────────────────────────────────────────

export const flightApi = {
  getLatest: (limit = 500, airborne_only = false) =>
    request<FlightsEnvelope>(
      `/api/v1/flights/?limit=${limit}&airborne_only=${airborne_only}`
    ).then((r) => r.flights ?? []),
};

// ── Health ────────────────────────────────────────────────────────────────

export const healthApi = {
  getFreshness: () =>
    request<DataFreshnessResponse>("/api/v1/health/freshness"),
};

// ── Route Planner ─────────────────────────────────────────────────────────

export const routeApi = {
  plan: (body: RoutePlanRequest) =>
    request<RoutePlanResponse>("/api/v1/routes/plan", {
      method: "POST",
      body: JSON.stringify(body),
    }),
};

// ── Routes (risk/ETA — ML microservice) ──────────────────────────────────────

export const routesApi = {
  getRisk: (params: {
    origin_lat: number;
    origin_lon: number;
    dest_lat: number;
    dest_lon: number;
    waypoints?: number;
  }) => {
    const q = new URLSearchParams({
      origin_lat: String(params.origin_lat),
      origin_lon: String(params.origin_lon),
      dest_lat:   String(params.dest_lat),
      dest_lon:   String(params.dest_lon),
      waypoints:  String(params.waypoints ?? 10),
    });
    return request<RouteRiskResponse>(`/api/v1/routes/risk?${q}`);
  },

  getETA: (params: {
    origin_lat: number;
    origin_lon: number;
    dest_lat: number;
    dest_lon: number;
    vessel_type?: string;
    speed_knots?: number;
    risk_score?: number;
  }) => {
    const q = new URLSearchParams({
      origin_lat: String(params.origin_lat),
      origin_lon: String(params.origin_lon),
      dest_lat:   String(params.dest_lat),
      dest_lon:   String(params.dest_lon),
    });
    if (params.vessel_type) q.set("vessel_type", params.vessel_type);
    if (params.speed_knots != null) q.set("speed_knots", String(params.speed_knots));
    if (params.risk_score  != null) q.set("risk_score",  String(params.risk_score));
    return request<RouteETAResponse>(`/api/v1/routes/eta?${q}`);
  },
};
