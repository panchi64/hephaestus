import { useNavigate } from "@solidjs/router";

/**
 * The auth gate renders the unlock or signup screen in place (see `~/lib/guards`), so
 * `/login` and `/signup` only exist for bookmarks and old toasts. Home shows the same
 * screen against a tree that reads no data, so this redirect commits immediately.
 */
export default function AuthRedirect() {
  useNavigate()("/", { replace: true });
  return null;
}
