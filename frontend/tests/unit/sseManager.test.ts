import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { Snapshot } from "../../src/contracts";
import { createSseManager } from "../../src/sseManager";
import { applyIncomingEvent, initialWsState } from "../../src/store";
import { MockEventSource } from "./utils/mockEventSource";

function makeSnapshot(lastAuditSeq: number): Snapshot {
  return {
    schema_version: "1",
    snapshot_version: lastAuditSeq,
    last_audit_seq: lastAuditSeq,
    project: {
      id: "proj_1",
      name: "Demo",
      workspace_root: "/tmp",
      why: "test"
    },
    persistent_layer: {
      original_intent: "intent",
      open_questions: []
    },
    working_layer: {
      active_assumptions: [],
      pending_plan_reconfirmations: [],
      deferred_replan_nodes: []
    },
    tree_state: {
      current_node_id: "NODE_1",
      current_gate_id: "GATE_1",
      node_registry: []
    }
  };
}

async function flushPromises() {
  await Promise.resolve();
  await Promise.resolve();
}

describe("sseManager", () => {
  beforeEach(() => {
    MockEventSource.reset();
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("rehydrates from snapshot and reconnects from last seq", async () => {
    const snapshots = [makeSnapshot(10), makeSnapshot(20)];
    const fetchSnapshot = vi.fn(async () => snapshots.shift() ?? makeSnapshot(20));
    const onSnapshot = vi.fn();
    const onStatus = vi.fn();
    let wsState = initialWsState;

    const manager = createSseManager({
      initialSeq: 0,
      fetchSnapshot,
      eventsUrl: (fromSeq) => `http://localhost/events?from_seq=${fromSeq}`,
      onSnapshot,
      onStatus,
      onEvent: (event) => {
        wsState = applyIncomingEvent(wsState, event);
      },
      eventSourceFactory: (url) => new MockEventSource(url),
      backoffMs: [500]
    });

    manager.start();
    await flushPromises();

    expect(fetchSnapshot).toHaveBeenCalledTimes(1);
    expect(MockEventSource.instances).toHaveLength(1);
    expect(MockEventSource.instances[0].url).toContain("from_seq=11");

    MockEventSource.instances[0].emitMessage({
      seq: 10,
      event_id: "evt_stale",
      type: "DELTA_APPLIED",
      payload: {}
    });
    MockEventSource.instances[0].emitMessage({
      seq: 12,
      event_id: "evt_new",
      type: "DELTA_APPLIED",
      payload: {}
    });
    expect(wsState.lastSeq).toBe(12);

    MockEventSource.instances[0].emitError();
    await vi.advanceTimersByTimeAsync(500);
    await flushPromises();

    expect(fetchSnapshot).toHaveBeenCalledTimes(2);
    expect(MockEventSource.instances).toHaveLength(2);
    expect(MockEventSource.instances[1].url).toContain("from_seq=21");

    manager.stop();
  });
});

