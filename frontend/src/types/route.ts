/**
 * TypeScript types for route planning — mirrors backend app/schemas/route_plan.py
 */

export type CargoPriority = "high" | "medium" | "low";
export type RouteMode = "sea" | "air";
export type RiskLevel = "low" | "medium" | "high" | "critical";

export interface CarrierQuote {
  name: string;
  price_usd: number;
  transit_days: number;
  notes?: string | null;
}

export interface RouteRiskFactor {
  type: string;
  description: string;
  severity: number;
}

export interface PlannedRoute {
  id: string;          // "safest" | "fastest" | "cheapest" | "air_express"
  label: string;
  mode: RouteMode;
  colour: string;      // hex — used by deck.gl PathLayer
  waypoints: [number, number][];   // [[lon, lat], ...]
  distance_km: number;
  eta_days: number;
  cost_usd: number;
  risk_score: number;
  risk_level: RiskLevel;
  risk_factors: RouteRiskFactor[];
  carriers: CarrierQuote[];
  via: string[];
}

export interface RoutePlanRequest {
  origin: string;
  destination: string;
  priority: CargoPriority;
  cargo_weight_tons: number;
  cargo_description?: string;
}

export interface RoutePlanResponse {
  origin: string;
  destination: string;
  origin_coords: [number, number];      // [lon, lat]
  destination_coords: [number, number];
  routes: PlannedRoute[];
  generated_at: string;
  data_sources: string[];
}
