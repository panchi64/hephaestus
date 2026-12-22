import { openThread } from "~/features/chat/data";
import { ensureUnlocked } from "~/features/private";
import { isApiError } from "~/lib/api";
import { findWaitingPrivateThread } from "~/lib/stores/notifications";
import { toast } from "~/ui";

/** Ask for the PIN, then open the private thread that waits on the operator. Which one it
 *  is can only be asked once the area is open. */
export async function openWaitingPrivateThread(): Promise<void> {
  try {
    if (!(await ensureUnlocked())) return;
    const id = await findWaitingPrivateThread();
    if (id === null) toast.info("No private thread is waiting any more.");
    else openThread(id);
  } catch (err) {
    toast.error(
      isApiError(err)
        ? `Couldn't open the private thread: ${err.detail}`
        : "Couldn't open the private thread.",
    );
  }
}
