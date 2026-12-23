import { createEffect } from "solid-js";
import { useLocation } from "@solidjs/router";
import { useMediaQuery } from "~/lib/useMediaQuery";
import { useOverlay } from "~/ui";
import {
  NARROW_WINDOW,
  closeRailOverPage,
  railOverPage,
  setRailNarrow,
} from "./railShape";

/** Follows the window's width, and gives the rail open over the page what any overlay has:
 *  Esc, a backdrop, Tab kept inside and focus given back. Going anywhere closes it. */
export function useNarrowRail(
  root: () => HTMLElement | undefined,
): ReturnType<typeof useOverlay> {
  // Runs on mount too, which puts away a rail left open when the shell was last torn down.
  createEffect(useMediaQuery(NARROW_WINDOW), (narrow) => setRailNarrow(narrow));

  const location = useLocation();
  createEffect(
    () => location.pathname + location.search,
    () => closeRailOverPage(),
    { defer: true },
  );

  return useOverlay({
    open: railOverPage,
    dialog: true,
    root,
    onDismiss: closeRailOverPage,
  });
}
