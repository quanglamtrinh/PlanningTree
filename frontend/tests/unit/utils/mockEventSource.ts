type MessageHandler = ((event: MessageEvent<string>) => void) | null;
type ErrorHandler = ((event: Event) => void) | null;

export class MockEventSource {
  static instances: MockEventSource[] = [];

  url: string;
  onmessage: MessageHandler = null;
  onerror: ErrorHandler = null;
  closed = false;

  constructor(url: string) {
    this.url = url;
    MockEventSource.instances.push(this);
  }

  emitMessage(payload: unknown) {
    if (this.closed || !this.onmessage) {
      return;
    }
    this.onmessage({ data: JSON.stringify(payload) } as MessageEvent<string>);
  }

  emitError() {
    if (this.closed || !this.onerror) {
      return;
    }
    this.onerror(new Event("error"));
  }

  close() {
    this.closed = true;
  }

  static reset() {
    MockEventSource.instances = [];
  }
}

