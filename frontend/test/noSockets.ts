/* Preload for every test. A stream is opened over a WebSocket first (`lib/stream/openStream.ts`),
   and Bun has a real one, so a test would dial whatever backend runs on this machine. This one
   never opens, which sends the stream to the `fetch` a test replaces. */

class ClosedSocket {
  onclose: ((event: { wasClean: boolean }) => void) | null = null;
  constructor() {
    queueMicrotask(() => this.onclose?.({ wasClean: false }));
  }
  close(): void {}
}

Object.defineProperty(globalThis, "WebSocket", {
  value: ClosedSocket,
  configurable: true,
  writable: true,
});
