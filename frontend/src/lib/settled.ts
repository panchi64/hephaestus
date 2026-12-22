import { createEffect, createSignal, type Accessor } from "solid-js";

export interface Settled<T> {
  /** The last value the read landed, or undefined before the first; never waits. */
  value: Accessor<T | undefined>;
  failed: Accessor<boolean>;
  /** What the latest read failed with; undefined once one succeeds. */
  error: Accessor<unknown>;
  /** Counts every attempt that ended, success or failure, so a caller can tell a repeat
   *  of the same outcome from no answer at all. */
  landed: Accessor<number>;
}

/** Follows an async read for code that must not wait on it — a derivation feeding a
 *  control that is already on screen, or a lookup in an event handler. Anything that
 *  renders the read itself belongs under a `Loading` boundary instead. */
export function createSettled<T>(read: Accessor<T>): Settled<T> {
  const [value, setValue] = createSignal<T | undefined>();
  const [failed, setFailed] = createSignal(false);
  const [error, setError] = createSignal<unknown>();
  const [landed, setLanded] = createSignal(0);
  createEffect(read, {
    effect: (v) => {
      setFailed(false);
      setError(undefined);
      setValue(() => v);
      setLanded((n) => n + 1);
    },
    error: (err) => {
      setFailed(true);
      setError(() => err);
      setLanded((n) => n + 1);
    },
  });
  return { value, failed, error, landed };
}
