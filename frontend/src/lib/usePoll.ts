import { createEffect, createMemo, onSettled, type Accessor } from "solid-js";

export interface PollOptions {
  /** Poll only while this is true; the interval starts and stops with it. */
  while?: Accessor<boolean>;
  /** Skip a tick while the tab is hidden, and refresh as soon as it shows again (while
   *  polling). */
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
      const id = setInterval(() => {
        if (!options.visibleOnly || document.visibilityState === "visible")
          refresh();
      }, ms);
      return () => clearInterval(id);
    },
  );
  onSettled(() => {
    const onVisible = () => {
      if (active() && document.visibilityState === "visible") refresh();
    };
    const onFocus = () => {
      if (active()) refresh();
    };
    if (options.visibleOnly)
      document.addEventListener("visibilitychange", onVisible);
    if (options.onFocus) window.addEventListener("focus", onFocus);
    return () => {
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("focus", onFocus);
    };
  });
}
