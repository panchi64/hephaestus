import { createEffect } from "solid-js";
import { useLocation } from "@solidjs/router";
import { threadTitle } from "~/lib/stores/threadTitle";
import { CHAT } from "./nav/areas";
import { itemForPath } from "./nav";

const BRAND = "Hephaestus";

/** Routes that aren't in the sidebar nav. */
const STATIC_TITLES: Record<string, string> = {
  "/": "Overview",
  "/login": "Sign in",
  "/signup": "Sign up",
  "/bench": "Bench",
  "/dev/onboarding": "Onboarding bench",
};

/** `thread` is what the chat page's thread is called, when it has a name to give. */
export function titleFor(pathname: string, thread: string | null): string {
  if (STATIC_TITLES[pathname]) return STATIC_TITLES[pathname];
  // The rail's own longest-prefix rule, so a detail route is titled by its surface.
  const item = itemForPath(pathname);
  if (!item) return "Page not found";
  return (item.href === CHAT.href && thread) || item.label;
}

/** Keeps `document.title` on the current route, so no screen sets its own. Call once at
 *  the app root. */
export function usePageTitle(): void {
  const location = useLocation();
  createEffect(
    () => titleFor(location.pathname, threadTitle()),
    (title) => {
      document.title = `${title} · ${BRAND}`;
    },
  );
}
