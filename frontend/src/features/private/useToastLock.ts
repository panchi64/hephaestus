import { createEffect } from "solid-js";
import { toast } from "~/ui";
import { privateUnlocked } from "./store";

/** Takes the toasts away as the area shuts, except those whose action says it can't be about
 *  a private thread: any other can name one's file or sub-agent. Signing out takes them all,
 *  so this is mounted above the auth gate, which takes the shell away. */
export function useToastLock(signedIn: () => boolean): void {
  createEffect(
    () => ({ signedIn: signedIn(), open: privateUnlocked() }),
    (now, was) => {
      if (was?.signedIn && !now.signedIn) toast.clear();
      else if (was?.open && !now.open) toast.clearForLock();
    },
  );
}
