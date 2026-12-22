import { createEffect } from "solid-js";
import { toast } from "~/ui";
import { privateUnlocked } from "./store";

/** Takes the toasts away as the area shuts: one can name a private thread's file or
 *  sub-agent, and a toast doesn't say which thread it is about. */
export function useToastLock(): void {
  createEffect(
    () => privateUnlocked(),
    (open, was) => {
      if (was && !open) toast.clear();
    },
  );
}
