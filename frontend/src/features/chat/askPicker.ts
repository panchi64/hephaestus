import { createMemo, createSignal, type Accessor } from "solid-js";
import type { Subagent } from "./data";

export interface AskPicker {
  /** The one whose ask is drawn. */
  shown: Accessor<Subagent | undefined>;
  /** Where it stands among those asking, from 1. */
  position: Accessor<number>;
  next: () => void;
}

interface Held {
  id: string | undefined;
  /** The pick already acted on. */
  pick: { id: string } | null;
}

/** Which of several asks is drawn. It holds until it is settled or passed over: one that
 *  arrives must not take its place under a click on Approve. Call inside a reactive root. */
export function createAskPicker(asking: Accessor<Subagent[]>): AskPicker {
  const [pick, setPick] = createSignal<{ id: string } | null>(null);
  const find = (id: string | undefined) =>
    asking().find((agent) => agent.id === id);
  const held = createMemo<Held>((prev) => {
    // A pick counts once: the agent it named can settle, and ask again later.
    const wanted = pick() === prev?.pick ? undefined : pick()?.id;
    const shown = find(wanted) ?? find(prev?.id) ?? asking()[0];
    return { id: shown?.id, pick: pick() };
  });
  const at = () => asking().findIndex((agent) => agent.id === held().id);
  return {
    shown: () => find(held().id),
    position: () => at() + 1,
    next: () => {
      const following = asking()[(at() + 1) % asking().length];
      if (following) setPick({ id: following.id });
    },
  };
}
