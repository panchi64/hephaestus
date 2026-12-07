/**
 * The thread's sub-agents, kept current for as long as any of them is working.
 *
 * Created once by the room and handed to whoever wants it, the same as the branch beside
 * it: the header does not want it today, but the panel and the surface registry both do,
 * and two reads of one endpoint are two answers that disagree while either is in flight.
 *
 * **It polls, and that is the design rather than a shortcut.** A sub-agent outlives every
 * stream there is to hang it on — its own ends when it does, and the launching turn's ends
 * long before that — so "tell me when this changes" would need a third stream fanning the
 * others in, held open per conversation for as long as anyone might look. Re-asking a
 * local endpoint for a short list is the same information without that machine, and it is
 * also the only version that is right after a restart.
 *
 * **Only while something is live.** The interval starts when a sub-agent is working and
 * stops when the last one finishes, so a thread whose sub-agents are all done — which is
 * most threads, most of the time — costs exactly one request when it is opened. A card
 * that has finished cannot change again.
 */

import { createEffect, createMemo, createSignal } from "solid-js";
import { createSettled } from "~/lib/settled";
import { usePoll } from "~/lib/usePoll";
import {
  fetchSubagents,
  isLive,
  type Subagent,
  type SubagentsRead,
} from "./data";

/** How often to re-ask while something is working. Fast enough that a context ring and a
 *  status read as live, slow enough to be invisible: the answer is a short list from a
 *  local process, and nothing here is worth a stream. */
const POLL_MS = 3000;

export interface SubagentsApi {
  /** What consumers read: the last answer that actually came back *for this thread*. */
  latest: () => Subagent[];
  refetch: () => void;
}

/**
 * `revision` is bumped by the caller when a turn settles — the moment a launch is most
 * likely to have just happened, so the first card appears without waiting for a tick.
 *
 * **A signal of its own, not the read's value.** A read that *failed* must
 * not empty the panel, since a dropped request says nothing about what the thread has
 * running. So the last answer that actually came back is held here, and a failure leaves
 * it standing — but only for the thread it was read for: each answer is tagged with its
 * thread, and a switch reads empty until the new thread's own answer lands, rather than
 * showing the cards of the one just left.
 */
export function createSubagentsState(
  conversationId: () => string | null,
  revision: () => number,
): SubagentsApi {
  const [reloads, setReloads] = createSignal(0);
  const refetch = (): void => {
    setReloads((n) => n + 1);
  };
  const subagents = createSettled(
    createMemo(() => {
      const id = conversationId();
      revision();
      reloads();
      return id === null
        ? undefined
        : fetchSubagents(id).then((read) => ({ id, read }));
    }),
  ).value;
  const [known, setKnown] = createSignal<{
    id: string;
    list: Subagent[];
  } | null>(null);

  /** The latest answer, if it is for the thread on screen. */
  const current = (): SubagentsRead | undefined => {
    const held = subagents();
    return held && held.id === conversationId() ? held.read : undefined;
  };

  createEffect(
    () => ({ read: current(), id: conversationId() }),
    ({ read, id }) => {
      if (read?.ok && id) setKnown({ id, list: read.subagents });
    },
  );

  const latest = (): Subagent[] => {
    const held = known();
    return held && held.id === conversationId() ? held.list : [];
  };

  // A read that failed keeps the poll going against what was last known, because giving
  // up on the one request that could correct it is the last thing to do about a dropped
  // request.
  const anyLive = createMemo(() => {
    const read = current();
    if (read === undefined) return false;
    return (read.ok ? read.subagents : latest()).some(isLive);
  });
  usePoll(refetch, POLL_MS, { while: anyLive, visibleOnly: true });

  return { latest, refetch };
}
