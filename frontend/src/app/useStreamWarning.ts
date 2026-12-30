import { createEffect } from "solid-js";
import { crowded, type Carrier } from "~/lib/stream/streamCount";
import { toast } from "~/ui";

const WARNING: Record<Carrier, string> = {
  socket:
    "This browser is almost out of live connections, so new replies may stop loading. Close some Hephaestus windows.",
  http: "This browser is almost out of connections, so pages may stop loading. Close some Hephaestus windows. Something is blocking WebSockets, which allow many more: check for a proxy or an extension.",
};

/** Says so before the browser runs out of connections, since what follows looks like a
 *  backend that has stopped answering. */
export function useStreamWarning(): void {
  createEffect(crowded, (carrier) => {
    if (!carrier) return;
    // No timeout: it explains what the operator may only notice later.
    const id = toast.warn(WARNING[carrier], {
      duration: 0,
      outlivesLock: true,
    });
    return () => toast.dismiss(id);
  });
}
