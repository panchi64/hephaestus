/**
 * Consume a Server-Sent Events stream that has no end of its own, such as the notification
 * feed. Unlike `./runStream.ts` it never gives up: no per-run UI waits on it, so it keeps
 * reconnecting rather than surface a "detached" state.
 */
import { API_BASE } from "~/lib/config";
import { getToken } from "~/lib/api/token";
import { handleAuthFailure } from "~/lib/api/client";
import { setBackendReachable } from "~/lib/stores/connectivity";
import { createFrameSplitter, parseFrame, type Frame } from "./frame";

export type LiveStreamState = "connecting" | "open" | "reconnecting";

export interface LiveStreamOptions<T> {
  path: string;
  onFrame: (frame: Frame<T>) => void;
  onStateChange?: (state: LiveStreamState) => void;
  /** Whether the backend answered, said before the state change it leads to. */
  onReachable?: (reachable: boolean) => void;
  /** Fired whenever the connection says anything, keepalives included. */
  onAlive?: () => void;
  signal?: AbortSignal;
  /** A `retry` event on it cuts a backoff short. */
  retry?: EventTarget;
  /** Read at each connection, e.g. for a `Last-Event-ID` that moves with the events. */
  headers?: () => Record<string, string>;
}

const RECONNECT_BASE_DELAY_MS = 500;
const RECONNECT_MAX_DELAY_MS = 10_000;
// The backend flushes a keepalive comment every ~15s, so a longer silence is a dead
// connection.
const READ_TIMEOUT_MS = 30_000;
/** How long a connection stays up before the ones that failed ahead of it are forgotten.
 *  Not a frame received, since a server that closes every connection at once can send one. */
const HEALTHY_AFTER_MS = 5_000;

/** Resolves after `ms`, on abort or `retry`, or as soon as the page is online or visible
 *  again, so a laptop that slept through a backend restart doesn't wait out its last backoff. */
function delay(
  ms: number,
  signal?: AbortSignal,
  retry?: EventTarget,
): Promise<void> {
  return new Promise((resolve) => {
    let done = false;
    const finish = () => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      window.removeEventListener("online", finish);
      document.removeEventListener("visibilitychange", onVisible);
      signal?.removeEventListener("abort", finish);
      retry?.removeEventListener("retry", finish);
      resolve();
    };
    const onVisible = () => {
      if (document.visibilityState === "visible") finish();
    };
    const timer = setTimeout(finish, ms);
    window.addEventListener("online", finish);
    document.addEventListener("visibilitychange", onVisible);
    signal?.addEventListener("abort", finish);
    retry?.addEventListener("retry", finish);
  });
}

/** Stream events until aborted, or until the backend rejects the session with a 401 or 423.
 *
 *  Holding no token is not an exit: a workspace with the auth gate off is unlocked without
 *  one, so the caller decides whether the session is authenticated. */
export async function streamLive<T>(
  options: LiveStreamOptions<T>,
): Promise<void> {
  const { path, onFrame, onStateChange, signal, headers } = options;
  let failures = 0;
  let hasConnectedOnce = false;
  const reached = (reachable: boolean): void => {
    setBackendReachable(reachable);
    options.onReachable?.(reachable);
  };
  const backOff = (): Promise<void> => {
    onStateChange?.("reconnecting");
    const ms = Math.min(
      RECONNECT_BASE_DELAY_MS * 2 ** failures,
      RECONNECT_MAX_DELAY_MS,
    );
    failures += 1;
    return delay(ms, signal, options.retry);
  };

  while (!signal?.aborted) {
    onStateChange?.(hasConnectedOnce ? "reconnecting" : "connecting");
    let healthy: ReturnType<typeof setTimeout> | undefined;
    let dropped = false;
    try {
      const token = getToken();
      const res = await fetch(`${API_BASE}${path}`, {
        headers: {
          Accept: "text/event-stream",
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
          ...headers?.(),
        },
        credentials: "omit",
        signal,
      });
      if (res.status === 401 || res.status === 423) {
        handleAuthFailure();
        return;
      }
      if (!res.ok || !res.body) throw new Error(`stream HTTP ${res.status}`);
      reached(true);
      hasConnectedOnce = true;
      onStateChange?.("open");
      healthy = setTimeout(() => {
        failures = 0;
      }, HEALTHY_AFTER_MS);

      const reader = res.body.getReader();
      const framesOf = createFrameSplitter();
      for (;;) {
        let timer: ReturnType<typeof setTimeout> | undefined;
        const result = await Promise.race([
          reader.read(),
          new Promise<"timeout">((resolve) => {
            timer = setTimeout(() => resolve("timeout"), READ_TIMEOUT_MS);
          }),
        ]).finally(() => clearTimeout(timer));
        if (result === "timeout") {
          await reader.cancel().catch(() => {});
          break;
        }
        if (result.done) {
          // A server that keeps accepting and closing would otherwise be reconnected to in
          // a tight loop.
          dropped = true;
          break;
        }
        if (!signal?.aborted) options.onAlive?.();
        for (const text of framesOf(result.value)) {
          // A chunk can already be read when the signal fires.
          if (signal?.aborted) return;
          const frame = parseFrame<T>(text);
          if (frame) onFrame(frame);
        }
      }
    } catch {
      if (signal?.aborted) return;
      reached(false);
      dropped = true;
    } finally {
      clearTimeout(healthy);
    }
    if (dropped && !signal?.aborted) await backOff();
  }
}
