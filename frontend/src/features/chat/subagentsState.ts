/**
 * The thread's sub-agents, kept current for as long as any of them is working. Created
 * once by the room, so every view of them reads one answer.
 *
 * It polls, because a sub-agent outlives every stream there is to hang it on: its own ends
 * with it, and the launching turn's long before. A thread whose sub-agents are all done
 * costs one request when it is opened.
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

const POLL_MS = 3000;

/** How many more times to ask once the last one settles: its report wakes the thread a
 *  moment later, and `latestRunId` is how the room finds that run. Counted in reads, since
 *  a hidden tab makes none. */
const WAKE_GRACE_READS = 5;

export interface SubagentsApi {
  /** The last answer that came back for the thread on screen. */
  latest: () => Subagent[];
  /** The newest run on the thread itself, live or ended, as of that answer. Undefined
   *  before the first one. */
  latestRunId: () => string | null | undefined;
  refetch: () => void;
}

/** `revision` changes when the caller knows of a launch, or a turn settles. Nothing is asked
 *  between reads while no agent is live, so a launch would otherwise go unseen. */
export function createSubagentsState(
  conversationId: () => string | null,
  revision: () => unknown,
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
  // Held apart from the read, tagged with its thread: a failed read must not empty the
  // panel, and a switch must not show the cards of the thread just left.
  const [known, setKnown] = createSignal<{
    id: string;
    read: SubagentsRead;
  } | null>(null);

  const current = (): SubagentsRead | undefined => {
    const held = subagents();
    return held && held.id === conversationId() ? held.read : undefined;
  };

  createEffect(
    () => ({ read: current(), id: conversationId() }),
    ({ read, id }) => {
      if (read?.ok && id) setKnown({ id, read });
    },
  );

  const held = (): SubagentsRead | undefined => {
    const last = known();
    return last && last.id === conversationId() ? last.read : undefined;
  };
  const latest = (): Subagent[] => held()?.subagents ?? [];

  // A failed read keeps the poll going against what was last known.
  const anyLive = createMemo(() => {
    const read = current();
    if (read === undefined) return false;
    return (read.ok ? read.subagents : latest()).some(isLive);
  });
  const [graceReads, setGraceReads] = createSignal(0);
  createEffect(
    () => ({ live: anyLive(), id: conversationId() }),
    ({ live, id }, prev) => {
      if (prev && prev.id !== id) setGraceReads(0);
      else if (prev?.live && !live) setGraceReads(WAKE_GRACE_READS);
    },
  );
  usePoll(
    () => {
      refetch();
      setGraceReads((n) => Math.max(0, n - 1));
    },
    POLL_MS,
    { while: () => anyLive() || graceReads() > 0, visibleOnly: true },
  );

  return {
    latest,
    latestRunId: () => held()?.latestRunId,
    refetch,
  };
}
