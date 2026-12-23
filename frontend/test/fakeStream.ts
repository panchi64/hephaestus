/** One connection to a fake event stream, driven by the test. */
export interface FakeConnection {
  open: boolean;
  lastEventId: string | null;
  say: (text: string) => void;
  end: () => void;
}

/** Answers a stream request, and adds its connection to `connections`. It ends as a real one
 *  does when the request is aborted. */
export function acceptStream(
  connections: FakeConnection[],
  init: RequestInit,
): Response {
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      const connection: FakeConnection = {
        open: true,
        lastEventId: new Headers(init.headers).get("Last-Event-ID"),
        say: (text) => controller.enqueue(new TextEncoder().encode(text)),
        end: () => {
          connection.open = false;
          controller.close();
        },
      };
      connections.push(connection);
      init.signal?.addEventListener("abort", () => {
        if (!connection.open) return;
        connection.open = false;
        controller.error(new DOMException("aborted", "AbortError"));
      });
    },
  });
  return new Response(body);
}
