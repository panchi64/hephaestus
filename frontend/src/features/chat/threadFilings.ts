/**
 * What this client knows of which threads are in the Private area, kept by thread because
 * the lock takes both the list row and the open thread away.
 */

import { createSignal } from "solid-js";
import { areaShut } from "./privateArea";
import { fileDrafts, type Filing } from "./threadDrafts";

export interface ThreadFilings {
  of: (id: string) => Filing;
  /** Take what the list, a thread's own read, its creation or a refusal says. The latest
   *  word stands. */
  file: (threads: readonly { id: string; private?: boolean }[]) => void;
  /** Treat a thread nothing has filed yet as private, or null to stop. */
  suspect: (id: string | null) => void;
  /** The thread treated as private that nothing has filed yet. */
  suspected: () => string | null;
  /** Whether the lock hides this thread. */
  isShut: (id: string) => boolean;
}

export function createThreadFilings(): ThreadFilings {
  const [filings, setFilings] = createSignal<ReadonlyMap<string, Filing>>(
    new Map(),
  );
  const [suspect, setSuspect] = createSignal<string | null>(null);
  const of = (id: string): Filing => filings().get(id) ?? "unknown";
  const suspected = (): string | null => {
    const id = suspect();
    return id !== null && of(id) === "unknown" ? id : null;
  };
  return {
    of,
    suspected,
    file: (threads) => {
      const said = threads.map(
        (t) => [t.id, t.private ? "private" : "ordinary"] as const,
      );
      for (const [id, filing] of said) fileDrafts(id, filing);
      setFilings((known) =>
        said.some(([id, filing]) => known.get(id) !== filing)
          ? new Map([...known, ...said])
          : known,
      );
    },
    suspect: setSuspect,
    isShut: (id) => areaShut() && (of(id) === "private" || suspected() === id),
  };
}
