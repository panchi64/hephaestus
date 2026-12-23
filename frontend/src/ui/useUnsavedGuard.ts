import { createEffect, createMemo, useContext } from "solid-js";
import { useBeforeLeave, useLocation, useNavigate } from "@solidjs/router";
import { askDiscard } from "./discard";
import { InDialog } from "./useOverlay";

/** The query key of the settings dialog, which opens over a page without unmounting it. */
const SETTINGS_PARAM = "settings";

const parse = (path: string): URL => new URL(path, "http://app");

/**
 * Whether a navigation takes a view away. `?settings=` opens, switches and closes the
 * settings dialog over any route: to the page beneath, that is not leaving, and to a pane
 * inside the dialog it is, while a new path under the same query is not.
 */
export function leavesView(
  from: string,
  to: string,
  inDialog: boolean,
): boolean {
  const a = parse(from);
  const b = new URL(to, a);
  const inSettings = inDialog && a.searchParams.has(SETTINGS_PARAM);
  if (a.pathname !== b.pathname && !inSettings) return true;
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
 * @param ask Asks whether to leave, for something at stake other than typed edits.
 * @returns Runs an action after asking, or at once when nothing is unsaved. For a way out
 *   that is not a navigation, such as an in-app Back.
 */
export function useUnsavedGuard(
  dirty: () => boolean,
  ask: () => Promise<boolean> = askDiscard,
): (action: () => void) => Promise<void> {
  const inDialog = useContext(InDialog);
  const unsaved = createMemo(() => dirty());
  // Set while an action the operator already agreed to runs, so its navigation isn't asked
  // about a second time.
  let agreed = false;
  const leave = (action: () => void): void => {
    agreed = true;
    try {
      action();
    } finally {
      agreed = false;
    }
  };
  const location = useLocation();
  const navigate = useNavigate();

  useBeforeLeave((e) => {
    if (agreed || e.defaultPrevented || !unsaved()) return;
    // Back and forward give a delta; the address bar already shows where they lead.
    const to =
      typeof e.to === "number"
        ? window.location.pathname + window.location.search
        : e.to;
    const from = e.from.pathname;
    if (!leavesView(from + e.from.search, to, inDialog)) return;
    e.preventDefault();
    void ask().then((discard) => {
      if (!discard) return;
      const target = parse(to);
      // The page took a new URL while the question was up (a new thread got its id), and
      // the operator meant to change only the query of the page they are on.
      const moved = target.pathname === from && location.pathname !== from;
      if (moved && typeof e.to === "string")
        leave(() => navigate(location.pathname + target.search, e.options));
      else e.retry(true);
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

  return async (action) => {
    if (!unsaved() || (await ask())) leave(action);
  };
}
