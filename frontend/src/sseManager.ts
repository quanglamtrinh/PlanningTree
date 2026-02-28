import type { AuditEvent, Snapshot } from "./contracts";

export type SseStatus = "disconnected" | "connecting" | "connected" | "reconnecting";

type EventSourceLike = {
  onmessage: ((event: MessageEvent<string>) => void) | null;
  onerror: ((event: Event) => void) | null;
  close: () => void;
};

type SseManagerOptions = {
  initialSeq: number;
  fetchSnapshot: () => Promise<Snapshot>;
  eventsUrl: (fromSeq: number) => string;
  onSnapshot: (snapshot: Snapshot) => void;
  onEvent: (event: AuditEvent) => void;
  onStatus: (status: SseStatus) => void;
  eventSourceFactory?: (url: string) => EventSourceLike;
  backoffMs?: number[];
};

const DEFAULT_BACKOFF_MS = [500, 1000, 2000, 4000, 8000];

export function createSseManager(options: SseManagerOptions) {
  const backoffMs = options.backoffMs ?? DEFAULT_BACKOFF_MS;
  const eventSourceFactory =
    options.eventSourceFactory ??
    ((url: string) => new EventSource(url) as unknown as EventSourceLike);

  let currentSeq = options.initialSeq;
  let reconnectAttempt = 0;
  let disposed = false;
  let source: EventSourceLike | null = null;
  let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  let connectEpoch = 0;

  function clearReconnectTimer() {
    if (reconnectTimer !== null) {
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
  }

  function closeSource() {
    if (source) {
      source.close();
      source = null;
    }
  }

  function scheduleReconnect() {
    if (disposed) {
      return;
    }
    options.onStatus("reconnecting");
    clearReconnectTimer();
    const index = Math.min(reconnectAttempt, backoffMs.length - 1);
    const delay = backoffMs[index];
    reconnectAttempt += 1;
    reconnectTimer = setTimeout(() => {
      void refreshSnapshotThenConnect("reconnecting");
    }, delay);
  }

  function openStream(fromSeq: number, epoch: number) {
    if (disposed || epoch !== connectEpoch) {
      return;
    }
    closeSource();
    const stream = eventSourceFactory(options.eventsUrl(fromSeq));
    source = stream;
    options.onStatus("connected");

    stream.onmessage = (message) => {
      if (disposed || epoch !== connectEpoch) {
        return;
      }
      try {
        const parsed = JSON.parse(message.data) as AuditEvent;
        if (typeof parsed.seq !== "number" || parsed.seq <= currentSeq) {
          return;
        }
        currentSeq = parsed.seq;
        options.onEvent(parsed);
      } catch {
        // Ignore malformed payloads.
      }
    };

    stream.onerror = () => {
      if (disposed || epoch !== connectEpoch) {
        return;
      }
      closeSource();
      scheduleReconnect();
    };
  }

  async function refreshSnapshotThenConnect(status: Extract<SseStatus, "connecting" | "reconnecting">) {
    if (disposed) {
      return;
    }
    options.onStatus(status);
    const epoch = ++connectEpoch;
    try {
      const snapshot = await options.fetchSnapshot();
      if (disposed || epoch !== connectEpoch) {
        return;
      }
      currentSeq = snapshot.last_audit_seq;
      options.onSnapshot(snapshot);
      reconnectAttempt = 0;
      openStream(currentSeq + 1, epoch);
    } catch {
      if (disposed || epoch !== connectEpoch) {
        return;
      }
      scheduleReconnect();
    }
  }

  return {
    start() {
      void refreshSnapshotThenConnect("connecting");
    },
    stop() {
      disposed = true;
      ++connectEpoch;
      clearReconnectTimer();
      closeSource();
      options.onStatus("disconnected");
    }
  };
}

