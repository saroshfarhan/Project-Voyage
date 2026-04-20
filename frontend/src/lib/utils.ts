import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

/** Merge Tailwind classes safely — handles conflicts and conditionals. */
export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

/** Format a number with thousands separators. */
export function formatNumber(n: number): string {
  return new Intl.NumberFormat().format(n);
}

/** Format knots → "12.5 kn" */
export function formatSpeed(knots: number | null | undefined): string {
  if (knots == null) return "—";
  return `${knots.toFixed(1)} kn`;
}

/** Format altitude in metres → "9,500 m" */
export function formatAltitude(m: number | null | undefined): string {
  if (m == null) return "—";
  return `${formatNumber(Math.round(m))} m`;
}

/** Format degrees → "045°" */
export function formatHeading(deg: number | null | undefined): string {
  if (deg == null) return "—";
  return `${String(Math.round(deg)).padStart(3, "0")}°`;
}

/** Seconds → human-readable age string: "2 min ago", "3 h ago" */
export function formatAge(seconds: number | null | undefined): string {
  if (seconds == null) return "never";
  if (seconds < 60) return `${Math.round(seconds)}s ago`;
  if (seconds < 3600) return `${Math.round(seconds / 60)}m ago`;
  if (seconds < 86400) return `${Math.round(seconds / 3600)}h ago`;
  return `${Math.round(seconds / 86400)}d ago`;
}

/** ISO string → HH:MM:SS UTC */
export function formatTimestamp(iso: string | null | undefined): string {
  if (!iso) return "—";
  return new Date(iso).toISOString().slice(11, 19) + " UTC";
}

/** Risk score (0–1) → colour class */
export function riskColour(score: number | null): string {
  if (score == null) return "text-slate-400";
  if (score < 0.25) return "text-accent-green";
  if (score < 0.50) return "text-accent-amber";
  if (score < 0.75) return "text-orange-400";
  return "text-accent-red";
}

/** Risk level → badge variant */
export function riskLevelVariant(
  level: string | null
): "success" | "warning" | "danger" | "neutral" {
  switch (level) {
    case "low":      return "success";
    case "medium":   return "warning";
    case "high":     return "danger";
    case "critical": return "danger";
    default:         return "neutral";
  }
}
