import { streamLive, type LiveStreamState } from "./liveStream";
import type { NotificationStreamEvent } from "./notificationEvents";

export type NotificationStreamState = LiveStreamState;

export interface NotificationStreamOptions {
  onEvent: (event: NotificationStreamEvent) => void;
  /** The thread list may have changed. Said on every connect, then at each change. */
  onThreadsChanged?: () => void;
  /** Fired on every transport state transition — lets the store surface a
   *  connection indicator without duplicating the transport's state machine. */
  onStateChange?: (state: NotificationStreamState) => void;
  signal?: AbortSignal;
  /** Resume from after this seq (e.g. when re-subscribing after a reload with
   *  a remembered high-water mark). */
  fromSeq?: number;
}

/** Stream `GET /notifications/stream`, replaying after a reconnect the notifications missed
 *  since the last seq seen. Ends as `streamLive` does.
 *
 *  It also carries `threads` frames, because browsers allow six connections per host across
 *  all tabs, too few to hold a second one open. Those have no seq and are not replayed. */
export function streamNotifications(
  options: NotificationStreamOptions,
): Promise<void> {
  const { onEvent, onThreadsChanged, onStateChange, signal, fromSeq } = options;
  let lastSeq: number | null = fromSeq ?? null;
  return streamLive<NotificationStreamEvent>({
    path: "/notifications/stream",
    onStateChange,
    signal,
    headers: () => {
      const headers: Record<string, string> = {};
      if (lastSeq !== null) headers["Last-Event-ID"] = String(lastSeq);
      return headers;
    },
    onFrame: ({ event, data }) => {
      if (event === "threads") {
        onThreadsChanged?.();
        return;
      }
      lastSeq = data.seq;
      onEvent(data);
    },
  });
}
