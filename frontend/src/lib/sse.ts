/**
 * Authenticated SSE stream reader using fetch() so bearer tokens stay in headers
 * (never leaked into query strings/URLs), supporting Last-Event-ID replay,
 * seq deduplication, ordering, and bounded client-side memory.
 */

import { getAccessToken } from "./api";

export interface StreamExecutionEvent {
  seq: number;
  event_type: string;
  node_id?: string | null;
  attempt_id?: string | null;
  from_state?: string | null;
  to_state?: string | null;
  payload: Record<string, unknown>;
  created_at: string;
}

export function mergeOrderedEvents(
  existing: StreamExecutionEvent[],
  incoming: StreamExecutionEvent[],
  maxEvents = 200
): StreamExecutionEvent[] {
  const bySeq = new Map<number, StreamExecutionEvent>();
  for (const ev of existing) bySeq.set(ev.seq, ev);
  for (const ev of incoming) bySeq.set(ev.seq, ev);
  const sorted = Array.from(bySeq.values()).sort((a, b) => a.seq - b.seq);
  return sorted.length > maxEvents ? sorted.slice(sorted.length - maxEvents) : sorted;
}

export function parseSseChunk(chunk: string): { events: StreamExecutionEvent[]; lastId: number } {
  const events: StreamExecutionEvent[] = [];
  let lastId = 0;
  for (const block of chunk.split("\n\n")) {
    const lines = block.split("\n");
    let dataLine = "";
    let idLine = "";
    for (const line of lines) {
      if (line.startsWith(":")) continue; // heartbeat comment
      if (line.startsWith("id:")) idLine = line.slice(3).trim();
      if (line.startsWith("data:")) dataLine += line.slice(5).trim();
    }
    if (idLine && /^\d+$/.test(idLine)) {
      lastId = Math.max(lastId, Number(idLine));
    }
    if (dataLine) {
      try {
        const parsed = JSON.parse(dataLine) as StreamExecutionEvent;
        if (typeof parsed.seq === "number") {
          events.push(parsed);
          lastId = Math.max(lastId, parsed.seq);
        }
      } catch {
        // Ignore malformed SSE event payload safely
      }
    }
  }
  return { events, lastId };
}

export async function fetchExecutionStream(
  executionId: string,
  lastEventId: number,
  signal: AbortSignal
): Promise<{ events: StreamExecutionEvent[]; lastId: number }> {
  const headers: Record<string, string> = {
    Accept: "text/event-stream",
    "Last-Event-ID": String(lastEventId),
  };
  const token = getAccessToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  const res = await fetch(`/api/v1/executions/${encodeURIComponent(executionId)}/stream`, {
    headers,
    signal,
  });
  if (!res.ok) {
    throw new Error(`SSE stream HTTP ${res.status}`);
  }
  const text = await res.text();
  return parseSseChunk(text);
}
