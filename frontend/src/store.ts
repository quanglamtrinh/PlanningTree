import type { AuditEvent } from "./contracts";

export type WsState = {
  lastSeq: number;
  events: AuditEvent[];
};

export const initialWsState: WsState = {
  lastSeq: 0,
  events: []
};

export function applyIncomingEvent(state: WsState, event: AuditEvent): WsState {
  if (event.seq <= state.lastSeq) {
    return state;
  }
  const nextEvents = [...state.events, event];
  const maxEvents = 200;
  return {
    lastSeq: event.seq,
    events: nextEvents.slice(-maxEvents)
  };
}

