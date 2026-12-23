import { createEffect, createMemo, onSettled, type Accessor } from "solid-js";

export interface PollOptions {
  /** Poll only while this is true; the interval starts and stops with it. */
  while?: Accessor<boolean>;
  /** Stop the interval while the tab is hidden; refresh and restart it as soon as the tab
   *  shows again (while polling). */
  visibleOnly?: boolean;
  /** Refresh when the window regains focus (while polling). */
  onFocus?: boolean;
}

/** Calls `refresh` every `ms` for as long as the calling owner lives. */
export function usePoll(
  refresh: () => void,
  ms: number,
  options: PollOptions = {},
): void {
  const active = createMemo(() => options.while?.() ?? true);
  createEffect(
    () => active(),
    (on) => {
      if (!on) return;
      let id: ReturnType<typeof setInterval> | undefined;
      const stop = () => clearInterval(id);
      const run = () => {
        stop();
        id = setInterval(refresh, ms);
      };
      if (!options.visibleOnly) {
        run();
        return stop;
      }
      const follow = () => {
        if (document.visibilityState === "visible") run();
        else stop();
      };
      const changed = () => {
        if (document.visibilityState === "visible") refresh();
        follow();
      };
      follow();
      document.addEventListener("visibilitychange", changed);
      return () => {
        document.removeEventListener("visibilitychange", changed);
        stop();
      };
    },
  );
  onSettled(() => {
    if (!options.onFocus) return;
    const onFocus = () => {
      if (active()) refresh();
    };
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  });
}
