import { streamLive, type LiveStreamState } from "./liveStream";
import type { NotificationStreamEvent } from "./notificationEvents";

export type NotificationStreamState = LiveStreamState;

export interface NotificationStreamOptions {
  onEvent: (event: NotificationStreamEvent) => void;
  /** The thread list may have changed. Said on every connect, then at each change. */
  onThreadsChanged?: () => void;
  onStateChange?: (state: NotificationStreamState) => void;
  signal?: AbortSignal;
}

/** Stream `GET /notifications/stream`, replaying after a reconnect the notifications missed
 *  since the last seq seen. Ends as `streamLive` does. Its `threads` frames have no seq and
 *  are not replayed. */
export function streamNotifications(
  options: NotificationStreamOptions,
): Promise<void> {
  const { onEvent, onThreadsChanged, onStateChange, signal } = options;
  let lastSeq: number | null = null;
  return streamLive<NotificationStreamEvent>({
    path: "/notifications/stream",
    onStateChange,
    signal,
    lastEventId: () => lastSeq,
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
