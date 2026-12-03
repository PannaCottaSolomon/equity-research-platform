import { useEffect, useRef } from "react";
import type { PlatformEvent } from "./api";

// Live updates: the API streams every platform event (server-sent events).
export function useEvents(onEvent: (event: PlatformEvent) => void) {
  const handler = useRef(onEvent);
  handler.current = onEvent;
  useEffect(() => {
    const source = new EventSource("/api/events");
    source.onmessage = (message) => handler.current(JSON.parse(message.data) as PlatformEvent);
    return () => source.close();
  }, []);
}

export const pct = (v: number | null | undefined, digits = 2) =>
  v == null ? "-" : `${(v * 100).toFixed(digits)}%`;
export const num = (v: number | null | undefined, digits = 4) =>
  v == null ? "-" : v.toLocaleString(undefined, { maximumFractionDigits: digits, minimumFractionDigits: digits });
export const when = (epochSeconds: number | null | undefined) =>
  epochSeconds ? new Date(epochSeconds * 1000).toLocaleString() : "-";

export const PALETTE = [
  "#2563eb", "#d97706", "#059669", "#dc2626", "#7c3aed", "#0891b2",
  "#db2777", "#65a30d", "#ea580c", "#4f46e5", "#0f766e", "#a16207",
];
