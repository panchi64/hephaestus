/**
 * One read about the open thread, fetched once for everyone who shows it.
 *
 * **The read never waits.** A plain read goes pending for the length of a refetch, so a
 * chip blinked out of the header and back in at exactly the moment the operator looks up
 * from a finished answer. The previous answer is held until the new one lands, and the
 * value is `undefined` before the first answer instead of holding the route.
 *
 * **The held value is tagged with the thread it was read for.** A thread switch is a
 * refetch like any other, and the held answer would otherwise be handed to the new
 * thread until its own landed.
 */

import { createMemo, createSignal } from "solid-js";
import { createSettled } from "~/lib/settled";

export interface ThreadRead<T> {
  latest: () => T | undefined;
  refetch: () => void;
}

/** `wanted` is the thread to ask about, or null for none; `revision` is bumped by the
 *  caller when a turn settles, since that is when the agent has just changed something. */
export function createThreadRead<T>(
  wanted: () => string | null,
  revision: () => number,
  read: (id: string) => Promise<T>,
): ThreadRead<T> {
  const [reloads, setReloads] = createSignal(0);
  const held = createSettled(
    createMemo(() => {
      const id = wanted();
      revision();
      reloads();
      return id === null
        ? undefined
        : read(id).then((value) => ({ id, value }));
    }),
  ).value;
  return {
    latest: () => {
      const answer = held();
      return answer && answer.id === wanted() ? answer.value : undefined;
    },
    refetch: () => {
      if (wanted() !== null) setReloads((n) => n + 1);
    },
  };
}
