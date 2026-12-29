import { api, isApiError } from "~/lib/api";
import { sleep } from "~/lib/sleep";

const RETRY_MS = 500;
const ATTEMPTS = 20;

/** Cancel whatever run holds the thread. Best-effort: it may have just ended. */
async function stopLiveRun(id: string): Promise<void> {
  try {
    const { active_run: run } = await api.get<{
      active_run: { id: string } | null;
    }>(`/conversations/${id}`);
    if (run) await api.post(`/runs/${run.id}/cancel`, { hold_inbox: true });
  } catch {
    // The next delete says whether the thread is still held.
  }
}

/** Hard-delete a scratch thread, first stopping a run that holds it. Best-effort: a delete
 *  that keeps failing leaves a row the listing hides. */
export async function discardThread(
  id: string,
  retryMs = RETRY_MS,
): Promise<void> {
  for (let attempt = 0; attempt < ATTEMPTS; attempt++) {
    if (attempt > 0) await sleep(retryMs);
    try {
      await api.del(`/conversations/${id}`);
      return;
    } catch (err) {
      // 409: a live run holds the thread, and a cancelled one takes a moment to let go.
      if (!isApiError(err) || err.status !== 409) return;
    }
    await stopLiveRun(id);
  }
}
