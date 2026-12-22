import { createSignal, type Accessor } from "solid-js";

export interface Draft {
  value: Accessor<string>;
  set: (next: string) => void;
  /** The field differs from what is stored. */
  dirty: Accessor<boolean>;
  /** Takes what a save stored. */
  keep: (saved: string) => void;
}

/** A typed field over a stored string. It reseeds only when the string itself changes, so
 *  a refetch that replaces the object holding it leaves a half-typed value alone. */
export function createDraft(stored: Accessor<string>): Draft {
  const [kept, setKept] = createSignal(() => stored());
  const [value, setValue] = createSignal(() => kept());
  return {
    value,
    set: (next) => {
      setValue(next);
    },
    dirty: () => value().trim() !== kept(),
    keep: (saved) => {
      setKept(saved);
      setValue(saved);
    },
  };
}
