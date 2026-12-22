import { createEffect, createMemo, useContext } from "solid-js";
import { useBeforeLeave } from "@solidjs/router";
import { askDiscard, discardThen } from "./discard";
import { InDialog } from "./useOverlay";

/** The query key of the settings dialog, which opens over a page without unmounting it. */
const SETTINGS_PARAM = "settings";

const parse = (path: string): URL => new URL(path, "http://app");

/**
 * Whether a navigation takes a view away. `?settings=` opens, switches and closes the
 * settings dialog on the current route, so to the page beneath it is not leaving, and to a
 * pane inside the dialog it is.
 */
export function leavesView(
  from: string,
  to: string,
  inDialog: boolean,
): boolean {
  const a = parse(from);
  const b = new URL(to, a);
  if (a.pathname !== b.pathname) return true;
  if (a.search === b.search) return false;
  if (inDialog) return true;
  return !(
    a.searchParams.has(SETTINGS_PARAM) || b.searchParams.has(SETTINGS_PARAM)
  );
}

/**
 * Asks before unsaved edits on a page or pane are lost to a link, the back button, a
 * closed tab, or a section switch.
 *
 * @param dirty Whether there are unsaved edits. A handler that saves and then navigates
 *   clears this and calls `flush()` first, or the navigation still sees the edits.
 * @returns Runs an action after asking, or at once when nothing is unsaved. For a way out
 *   that is not a navigation, such as an in-app Back.
 */
export function useUnsavedGuard(
  dirty: () => boolean,
): (action: () => void) => Promise<void> {
  const inDialog = useContext(InDialog);
  const unsaved = createMemo(() => dirty());
  // Set while an action the operator already agreed to runs, so its navigation isn't asked
  // about a second time.
  let agreed = false;

  useBeforeLeave((e) => {
    if (agreed || e.defaultPrevented || !unsaved()) return;
    // Back and forward give a delta; the address bar already shows where they lead.
    const to =
      typeof e.to === "number"
        ? window.location.pathname + window.location.search
        : e.to;
    if (!leavesView(e.from.pathname + e.from.search, to, inDialog)) return;
    e.preventDefault();
    void askDiscard().then((discard) => {
      if (discard) e.retry(true);
    });
  });

  createEffect(
    () => unsaved(),
    (on) => {
      if (!on) return;
      const beforeUnload = (e: BeforeUnloadEvent): void => e.preventDefault();
      window.addEventListener("beforeunload", beforeUnload);
      return () => window.removeEventListener("beforeunload", beforeUnload);
    },
  );

  return (action) =>
    discardThen(unsaved(), () => {
      agreed = true;
      try {
        action();
      } finally {
        agreed = false;
      }
    });
}
