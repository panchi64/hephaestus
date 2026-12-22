import { createEffect } from "solid-js";
import { privateStatus } from "~/features/private";
import { setPrivateAreaOpen } from "~/lib/stores/notifications";

/** Keeps the notification store on the Private area's lock. */
export function useNotificationLock(): void {
  createEffect(
    () => privateStatus()?.unlocked,
    (open) => {
      if (open !== undefined) setPrivateAreaOpen(open);
    },
  );
}
