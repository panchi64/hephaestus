import { createSignal, type Accessor } from "solid-js";

export interface LiveRead<T> {
  /** The last value that landed, or null before the first. */
  value: Accessor<T | null>;
  /** The last read's error, or null once a read succeeds. */
  failure: Accessor<{ error: unknown } | null>;
  set: (next: T) => void;
  refresh: () => Promise<void>;
}

/** A polled read held in plain signals, so a poll never puts a loading boundary back up.
 *  A failed read keeps the last value. */
export function liveRead<T>(read: () => Promise<T>): LiveRead<T> {
  const [landed, setLanded] = createSignal<{ data: T } | null>(null);
  const [failure, setFailure] = createSignal<{ error: unknown } | null>(null);
  const set = (data: T): void => {
    setLanded({ data });
    setFailure(null);
  };
  return {
    value: () => landed()?.data ?? null,
    failure,
    set,
    refresh: async () => {
      try {
        set(await read());
      } catch (error) {
        setFailure({ error });
      }
    },
  };
}
