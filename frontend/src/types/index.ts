/** Vessel position from GET /api/v1/vessels */
export interface VesselPosition {
  id: number;
  timestamp: string;
  mmsi: string;
  vessel_name: string | null;
  vessel_type: string | null;
  latitude: number;
  longitude: number;
  speed: number | null;
  heading: number | null;
  course: number | null;
  status: string | null;
  destination: string | null;
  source: string;
}

/** Flight position from GET /api/v1/flights */
export interface FlightPosition {
  id: number;
  timestamp: string;
  icao24: string;
  callsign: string | null;
  origin_country: string | null;
  latitude: number;
  longitude: number;
  altitude: number | null;
  on_ground: boolean;
  velocity: number | null;
  heading: number | null;
  vertical_rate: number | null;
  source: string;
}

/** Live WebSocket message */
export interface LivePositionMessage {
  type: "vessel" | "flight";
  mmsi?: string;
  icao24?: string;
  vessel_name?: string;
  callsign?: string;
  vessel_type?: string;
  lat: number;
  lon: number;
  speed?: number;
  heading?: number;
  ts: string;
}

/** Data freshness from GET /api/v1/health/freshness */
export interface SourceFreshness {
  last_fetch: string | null;
  age_seconds: number | null;
  status: "ok" | "stale" | "outdated" | "unknown";
}

export interface DataFreshnessResponse {
  sources: Record<string, SourceFreshness>;
  checked_at: string;
}

/** Route risk from GET /api/v1/routes/risk */
export interface RiskFactor {
  type: string;
  description: string;
  severity: number;
  contribution: number;
  latitude: number | null;
  longitude: number | null;
  source: string;
}

export interface RouteRiskResponse {
  risk_score: number | null;
  risk_level: string;
  confidence: number;
  factors: RiskFactor[];
  waypoints_scored?: number;
  route_length_km?: number;
  events_found?: number;
  recommendation: string;
  note?: string;
}

/** ETA from GET /api/v1/routes/eta */
export interface RouteETAResponse {
  distance_km: number;
  speed_knots: number;
  estimated_hours: number | null;
  estimated_hours_min: number;
  estimated_hours_max: number;
  weather_penalty_pct: number;
  vessel_type_used: string;
  note?: string;
}

/** Selected entity on the map */
export type SelectedEntity =
  | { kind: "vessel"; data: VesselPosition }
  | { kind: "flight"; data: FlightPosition }
  | null;
