"use client";

/**
 * Invisible client component that boots the WebSocket connection
 * for real-time vessel / flight positions. Mounted once in the
 * root layout so the socket is open regardless of which page the
 * user navigates to.
 */
import { useLivePositions } from "@/hooks/useLivePositions";

export function LiveBootstrap() {
  useLivePositions();
  return null;
}
