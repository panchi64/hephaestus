import { setBackendReachable } from "~/lib/stores/connectivity";
import { streamLive, type LiveStreamState } from "./liveStream";
import type { NotificationStreamEvent } from "./notificationEvents";
import {
  canShareAcrossWindows,
  createLeaderWatch,
  inOneWindow,
} from "./oneWindow";

export type NotificationStreamState = LiveStreamState;

export interface NotificationStreamOptions {
  onEvent: (event: NotificationStreamEvent) => void;
  /** The thread list may have changed. Said on every connect, then at each change. */
  onThreadsChanged?: () => void;
  onStateChange?: (state: NotificationStreamState) => void;
  signal?: AbortSignal;
}

/** What the window holding the connection passes on. */
type News =
  | {
      kind: "status";
      state: NotificationStreamState;
      /** The last seq seen, where a window taking over resumes. */
      seq: number | null;
      reachable: boolean;
    }
  | { kind: "event"; event: NotificationStreamEvent }
  | { kind: "threads" };

/** `ask` wants a status, and a retry now if the connection is waiting for one. `term` grows
 *  with each leader, so a displaced one that has yet to notice is told apart. */
type Word = { kind: "ask" } | { kind: "news"; term: number; news: News };

const SHARED_NAME = "heph.notifications";

const aborted = (signal: AbortSignal): Promise<void> =>
  new Promise((resolve) => {
    if (signal.aborted) resolve();
    else signal.addEventListener("abort", () => resolve(), { once: true });
  });

/** Stream `GET /notifications/stream`, replaying after a reconnect the notifications missed
 *  since the last seq seen. Ends as `streamLive` does.
 *
 *  Browsers allow six connections per host across all windows, so one window holds this one
 *  and passes on what it hears. For the same reason it also carries `threads` frames, which
 *  have no seq and are not replayed. */
export async function streamNotifications(
  options: NotificationStreamOptions,
): Promise<void> {
  const { onEvent, onThreadsChanged, onStateChange } = options;
  const signal = options.signal ?? new AbortController().signal;
  let seq: number | null = null;
  let state: NotificationStreamState | undefined;
  let reachable = true;
  const retry = new EventTarget();

  const status = (): News | undefined =>
    state && { kind: "status", state, seq, reachable };

  const connect = (
    ends: AbortSignal,
    tell: (news: News) => void,
  ): Promise<void> => {
    const tellStatus = (): void => {
      const now = status();
      if (now) tell(now);
    };
    return streamLive<NotificationStreamEvent>({
      path: "/notifications/stream",
      signal: ends,
      retry,
      headers: (): Record<string, string> =>
        seq === null ? {} : { "Last-Event-ID": String(seq) },
      onReachable: (up) => {
        reachable = up;
      },
      onStateChange: (next) => {
        state = next;
        onStateChange?.(next);
        tellStatus();
      },
      onAlive: tellStatus,
      onFrame: ({ event, data }) => {
        if (event === "threads") {
          onThreadsChanged?.();
          tell({ kind: "threads" });
          return;
        }
        seq = data.seq;
        onEvent(data);
        tell({ kind: "event", event: data });
      },
    });
  };

  if (!canShareAcrossWindows()) return connect(signal, () => {});

  const channel = new BroadcastChannel(SHARED_NAME);
  const say = (word: Word): void => channel.postMessage(word);
  const watch = createLeaderWatch(() => say({ kind: "ask" }));
  /** The latest term heard of, this window's own included. */
  let term = 0;
  /** Ends this window's connection, while it leads. */
  let stepDown: (() => void) | undefined;

  const take = (news: News): void => {
    if (news.kind === "threads") {
      onThreadsChanged?.();
    } else if (news.kind === "event") {
      // A new leader replays what it missed, which this window may have had already.
      if (seq !== null && news.event.seq <= seq) return;
      seq = news.event.seq;
      onEvent(news.event);
    } else {
      if (news.seq !== null) seq = Math.max(seq ?? 0, news.seq);
      reachable = news.reachable;
      setBackendReachable(reachable);
      if (news.state === state) return;
      state = news.state;
      onStateChange?.(state);
      // What the backend says on connect went out before this window was listening.
      if (state === "open") onThreadsChanged?.();
    }
  };

  channel.onmessage = ({ data: word }: MessageEvent<Word>) => {
    if (word.kind === "ask") {
      if (!stepDown) return;
      const news = status();
      if (news) say({ kind: "news", term, news });
      retry.dispatchEvent(new Event("retry"));
      return;
    }
    if (word.term < term || (stepDown && word.term === term)) return;
    term = word.term;
    stepDown?.();
    watch.heard();
    take(word.news);
  };

  try {
    await inOneWindow({
      name: SHARED_NAME,
      signal,
      watch,
      lead: async (ends) => {
        const displaced = new AbortController();
        const mine = Math.max(Date.now(), term + 1);
        const step = (): void => {
          stepDown = undefined;
          displaced.abort();
        };
        term = mine;
        stepDown = step;
        try {
          await connect(AbortSignal.any([ends, displaced.signal]), (news) =>
            say({ kind: "news", term: mine, news }),
          );
          // Returning would end the job here; the lost lock is what sends this window back
          // to following.
          if (displaced.signal.aborted) await aborted(ends);
        } finally {
          if (stepDown === step) stepDown = undefined;
        }
      },
    });
  } finally {
    channel.close();
  }
}
