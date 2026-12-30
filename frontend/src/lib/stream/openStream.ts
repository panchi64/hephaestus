/**
 * Open one of the backend's event streams. It comes over a WebSocket (`WS /stream`), because
 * browsers allow six ordinary connections to a host across all windows and an open stream
 * would hold one. The answer is a plain `Response`, so a caller reads it as it would `fetch`.
 */
import { getToken } from "~/lib/api/token";
import { API_BASE } from "~/lib/config";
import { countStream } from "./streamCount";

export interface OpenStreamOptions {
  signal?: AbortSignal;
  /** Resume after this event. */
  lastEventId?: number | null;
}

/** The socket never answered, as opposed to one that did and was then lost. */
class SocketUnavailable extends Error {}

const ANSWER_TIMEOUT_MS = 5_000;
/** How long streams skip the socket after one timed out, so that each doesn't wait again. */
const SKIP_SOCKET_MS = 60_000;
let skipSocketUntil = 0;

const aborted = (): DOMException => new DOMException("aborted", "AbortError");

/** Resolves with the backend's status and a body to read, and rejects as `fetch` does when
 *  the backend can't be reached or `signal` aborts. */
export async function openStream(
  path: string,
  options: OpenStreamOptions = {},
): Promise<Response> {
  if (Date.now() < skipSocketUntil) return overHttp(path, options);
  try {
    return await overSocket(path, options);
  } catch (err) {
    if (!(err instanceof SocketUnavailable)) throw err;
    // A proxy in the way may refuse WebSockets, swallow them, or open one and drop it.
    return overHttp(path, options);
  }
}

async function overHttp(
  path: string,
  { signal, lastEventId }: OpenStreamOptions,
): Promise<Response> {
  const headers: Record<string, string> = { Accept: "text/event-stream" };
  const token = getToken();
  if (token) headers["Authorization"] = `Bearer ${token}`;
  if (lastEventId != null) headers["Last-Event-ID"] = String(lastEventId);
  const res = await fetch(`${API_BASE}${path}`, {
    headers,
    credentials: "omit",
    signal,
  });
  if (!res.ok || !res.body) return res;
  return new Response(counted(res.body, signal), { status: res.status });
}

/** `body`, counted as an open connection until it ends in any way. */
function counted(
  body: ReadableStream<Uint8Array>,
  signal: AbortSignal | undefined,
): ReadableStream<Uint8Array> {
  const reader = body.getReader();
  const release = countStream("http");
  const end = (): void => {
    signal?.removeEventListener("abort", end);
    release();
  };
  signal?.addEventListener("abort", end);
  return new ReadableStream<Uint8Array>({
    async pull(controller) {
      try {
        const { done, value } = await reader.read();
        if (!done) return controller.enqueue(value);
        end();
        controller.close();
      } catch (err) {
        end();
        controller.error(err);
      }
    },
    cancel(reason) {
      end();
      return reader.cancel(reason);
    },
  });
}

function overSocket(
  path: string,
  { signal, lastEventId }: OpenStreamOptions,
): Promise<Response> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(aborted());
      return;
    }
    const socket = new WebSocket(`${API_BASE.replace(/^http/, "ws")}/stream`);
    socket.binaryType = "arraybuffer";
    let release: (() => void) | undefined;
    let body: ReadableStreamDefaultController<Uint8Array> | undefined;

    const finish = (): void => {
      clearTimeout(answerTimer);
      signal?.removeEventListener("abort", onAbort);
      socket.onmessage = null;
      socket.onclose = null;
      socket.close();
      release?.();
    };
    /** Fails the wait for an answer, or the body once there is one. */
    const fail = (error: Error): void => {
      finish();
      if (body) body.error(error);
      else reject(error);
    };
    const onAbort = (): void => fail(aborted());
    signal?.addEventListener("abort", onAbort);
    const answerTimer = setTimeout(() => {
      skipSocketUntil = Date.now() + SKIP_SOCKET_MS;
      fail(new SocketUnavailable());
    }, ANSWER_TIMEOUT_MS);

    socket.onopen = () => {
      release = countStream("socket");
      socket.send(
        JSON.stringify({ path, token: getToken(), last_event_id: lastEventId }),
      );
    };
    socket.onmessage = ({ data }: MessageEvent<string | ArrayBuffer>) => {
      if (typeof data !== "string") {
        body?.enqueue(new Uint8Array(data));
        return;
      }
      clearTimeout(answerTimer);
      const answer = JSON.parse(data) as { status: number; body?: string };
      if (answer.status !== 200) {
        finish();
        resolve(new Response(answer.body, { status: answer.status }));
        return;
      }
      const stream = new ReadableStream<Uint8Array>({
        start: (controller) => {
          body = controller;
        },
        cancel: finish,
      });
      resolve(new Response(stream));
    };
    // Every failure ends in a close, so `onerror` has nothing to add.
    socket.onclose = ({ wasClean }) => {
      if (!body) fail(new SocketUnavailable());
      else if (wasClean) {
        finish();
        body.close();
      } else fail(new TypeError("The stream was cut off."));
    };
  });
}
