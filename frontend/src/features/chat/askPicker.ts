import { createMemo, createSignal, type Accessor } from "solid-js";
import type { Subagent } from "./data";

export interface AskPicker {
  /** The one whose ask is drawn. */
  shown: Accessor<Subagent | undefined>;
  /** Where it stands among those asking, from 1. */
  position: Accessor<number>;
  next: () => void;
}

/** Which of several asks is drawn. It holds until it is settled or passed over: one that
 *  arrives must not take its place under a click on Approve. Call inside a reactive root. */
export function createAskPicker(asking: Accessor<Subagent[]>): AskPicker {
  const [pickedId, setPickedId] = createSignal<string | null>(null);
  const find = (id: string | null | undefined) =>
    asking().find((agent) => agent.id === id);
  const shownId = createMemo<string | undefined>(
    (prev) => (find(pickedId()) ?? find(prev) ?? asking()[0])?.id,
  );
  const at = () => asking().findIndex((agent) => agent.id === shownId());
  return {
    shown: () => find(shownId()),
    position: () => at() + 1,
    next: () => setPickedId(asking()[(at() + 1) % asking().length]?.id ?? null),
  };
}
