/** API base URL — read from env, fall back to localhost for dev */
export const API_URL =
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

/** WebSocket URL derived from API_URL */
export const WS_URL = API_URL.replace(/^http/, "ws");

/** Carto dark basemap — free, no token required */
export const MAP_STYLE =
  "https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json";

/** Initial map viewport — centred on the Indian Ocean / key shipping lanes */
export const INITIAL_VIEW_STATE = {
  longitude: 72.0,
  latitude: 12.0,
  zoom: 3.2,
  pitch: 0,
  bearing: 0,
};

/** Refresh intervals (milliseconds) */
export const REFRESH_VESSELS_MS    = 30_000;   // 30 s
export const REFRESH_FLIGHTS_MS    = 60_000;   // 1 min
export const REFRESH_FRESHNESS_MS  = 60_000;   // 1 min

/** Deck.gl layer colours [R, G, B, A] */
export const VESSEL_COLOUR  = [0, 212, 255, 220]  as [number, number, number, number]; // cyan
export const FLIGHT_COLOUR  = [245, 166, 35, 200] as [number, number, number, number]; // amber
export const VESSEL_SELECTED_COLOUR = [0, 255, 150, 255] as [number, number, number, number];
