"use client";

import { useEffect, useRef } from "react";
import { WS_URL } from "@/lib/constants";
import { useLiveStore } from "@/stores/liveStore";
import type { LivePositionMessage } from "@/types";

const RECONNECT_DELAY_MS = 3_000;
const MAX_RECONNECT_DELAY_MS = 30_000;

/**
 * Opens a WebSocket to /api/v1/ws/live and feeds messages into the
 * live position store.  Reconnects automatically with exponential backoff.
 *
 * Call this once at the app root — it's a side-effect hook, not a data hook.
 */
export function useLivePositions() {
  const { upsertPosition, setWsStatus } = useLiveStore();
  const wsRef = useRef<WebSocket | null>(null);
  const delayRef = useRef(RECONNECT_DELAY_MS);
  const reconnectTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;

    function connect() {
      if (!mountedRef.current) return;

      setWsStatus("connecting");
      const url = `${WS_URL}/api/v1/ws/live`;
      const ws = new WebSocket(url);
      wsRef.current = ws;

      ws.onopen = () => {
        if (!mountedRef.current) { ws.close(); return; }
        setWsStatus("connected");
        delayRef.current = RECONNECT_DELAY_MS; // reset backoff on success
      };

      ws.onmessage = (event) => {
        try {
          const msg = JSON.parse(event.data) as LivePositionMessage;
          upsertPosition(msg);
        } catch {
          // malformed message — ignore
        }
      };

      ws.onerror = () => {
        setWsStatus("error");
      };

      ws.onclose = () => {
        if (!mountedRef.current) return;
        setWsStatus("disconnected");
        // Exponential backoff reconnect
        reconnectTimerRef.current = setTimeout(() => {
          delayRef.current = Math.min(delayRef.current * 2, MAX_RECONNECT_DELAY_MS);
          connect();
        }, delayRef.current);
      };
    }

    connect();

    return () => {
      mountedRef.current = false;
      if (reconnectTimerRef.current) clearTimeout(reconnectTimerRef.current);
      wsRef.current?.close();
    };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
}
