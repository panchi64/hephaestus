const CHECK_EVERY_MS = 1_000;
const ANSWER_WITHIN_MS = 2_000;
/** Longer than a working leader is ever silent: it hears a keepalive every ~15s, and drops a
 *  connection that says nothing for 30s. */
const SILENT_AFTER_MS = 45_000;

export interface LeaderWatch {
  /** The leader said something. */
  heard: () => void;
  /** Ask after the leader, and call `onGone` once it fails to answer a visible window.
   *  Returns what ends the watch. */
  start: (onGone: () => void) => () => void;
}

/** Tells a leader that is only quiet from one the browser has frozen, by asking. `ask` must
 *  make a working leader say something. */
export function createLeaderWatch(ask: () => void): LeaderWatch {
  let heardAt = 0;
  let askedAt: number | null = null;
  const askNow = (): void => {
    askedAt = Date.now();
    ask();
  };
  return {
    heard: () => {
      heardAt = Date.now();
      askedAt = null;
    },
    start: (onGone) => {
      heardAt = Date.now();
      const onVisible = (): void => {
        if (document.visibilityState === "visible") askNow();
      };
      const timer = setInterval(() => {
        const now = Date.now();
        if (document.visibilityState !== "visible") return;
        if (askedAt !== null) {
          if (now - askedAt >= ANSWER_WITHIN_MS) onGone();
        } else if (now - heardAt >= SILENT_AFTER_MS) {
          // Asked first: a window that slept may not have been handed what was said yet.
          askNow();
        }
      }, CHECK_EVERY_MS);
      document.addEventListener("visibilitychange", onVisible);
      askNow();
      return () => {
        clearInterval(timer);
        document.removeEventListener("visibilitychange", onVisible);
      };
    },
  };
}

export interface OneWindowOptions {
  /** Names the job across every window of this origin. */
  name: string;
  signal: AbortSignal;
  /** The job. It must run until its signal aborts, unless no window should go on with it. */
  lead: (signal: AbortSignal) => Promise<void>;
  watch: LeaderWatch;
}

/** Whether windows can agree on a leader. Plain http has no Web Locks away from localhost. */
export const canShareAcrossWindows = (): boolean =>
  "locks" in navigator && typeof BroadcastChannel !== "undefined";

/** Run `lead` in one window at a time, for as long as `signal` allows or until it returns.
 *  The next window takes over when the leader closes, and a visible one takes over from a
 *  leader the browser has frozen, which keeps its lock but answers nothing. */
export async function inOneWindow(options: OneWindowOptions): Promise<void> {
  const { name, signal, lead, watch } = options;
  let steal = false;
  while (!signal.aborted) {
    const turn = new AbortController();
    const ends = AbortSignal.any([signal, turn.signal]);
    let leading = false;
    let gone = false;
    const unwatch = watch.start(() => {
      gone = true;
      turn.abort();
    });
    try {
      // The API refuses `steal` and `signal` together; a steal never waits.
      await navigator.locks.request(
        name,
        steal ? { steal } : { signal: ends },
        () => {
          leading = true;
          unwatch();
          return lead(ends);
        },
      );
      return;
    } catch (err) {
      // An `AbortError` means the wait was given up, or another window took the lock.
      if (!(err instanceof DOMException && err.name === "AbortError")) {
        if (leading) throw err;
        // Locks are refused where site storage is blocked, so this window works alone.
        return lead(signal);
      }
    } finally {
      unwatch();
      turn.abort();
    }
    steal = gone;
  }
}
