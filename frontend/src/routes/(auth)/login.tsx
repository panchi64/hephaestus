import { useNavigate } from "@solidjs/router";

/**
 * `/login` and `/signup` are no longer surfaces — the auth gate renders the unlock or
 * signup screen in place, wherever the operator already is (see `~/lib/guards`). The
 * paths stay because bookmarks and old toasts point at them: send them home, where the
 * gate shows the same screen against a tree that reads no data, so this redirect
 * commits immediately.
 */
export default function AuthRedirect() {
  useNavigate()("/", { replace: true });
  return null;
}
