/** What keeps the thread list current without the operator doing anything. */

import { createEffect, createMemo, type Accessor } from "solid-js";
import { useNotifications } from "~/lib/stores/notifications";
import { threadListChanges } from "~/lib/stores/threadListChanges";
import { usePageVisible } from "~/lib/usePageVisible";
import { usePoll } from "~/lib/usePoll";
import { followSessionsChange, refreshSessions } from "./sessions";

/** Covers a change the stream failed to announce. */
const FALLBACK_POLL_MS = 60_000;

/** Re-reads the list whenever the backend says it changed, for as long as the calling owner
 *  lives and `signedIn` holds. A hidden tab reads nothing; showing it makes one read for
 *  whatever changed meanwhile. */
export function useSessionsFreshness(signedIn: Accessor<boolean>): void {
  const visible = usePageVisible();
  const following = createMemo(() => signedIn() && visible());
  const notifications = useNotifications();
  let answered = 0;
  createEffect(
    () => ({
      on: following(),
      changes: threadListChanges(),
      connected: notifications.connectionState === "open",
    }),
    ({ on, changes, connected }) => {
      if (!on || changes === answered) return;
      answered = changes;
      // A change is announced on every connect, so while disconnected the read can wait for it.
      if (connected) followSessionsChange();
    },
  );
  // Not `followSessionsChange`: this is also what gets past a read that never answers.
  usePoll(refreshSessions, FALLBACK_POLL_MS, { while: following });
}
