import { createMemo, createSignal, type Accessor } from "solid-js";

export interface Draft {
  value: Accessor<string>;
  set: (next: string) => void;
  /** The field differs from what is stored. */
  dirty: Accessor<boolean>;
  /**
   * Takes what a save stored. Text typed since the save began stays, and stays dirty.
   *
   * @param saved What the backend holds now.
   * @param sent What the field held when the save began.
   */
  keep: (saved: string, sent: string) => void;
}

const same = (a: string, b: string): boolean => a.trim() === b.trim();

/**
 * A typed field over a stored string. A stored value that changes reaches the field only
 * while nothing unsaved is typed in it.
 *
 * @param stored The string as it was last read.
 */
export function createDraft(stored: Accessor<string>): Draft {
  // A memo, so a refetch that brings the same string doesn't rerun the field.
  const read = createMemo(() => stored());
  const [field, setField] = createSignal<{ text: string; stored: string }>(
    (prev) => {
      const now = read();
      return prev && !same(prev.text, prev.stored)
        ? { text: prev.text, stored: now }
        : { text: now, stored: now };
    },
  );
  return {
    value: () => field().text,
    set: (next) => {
      setField((f) => ({ ...f, text: next }));
    },
    dirty: () => !same(field().text, field().stored),
    keep: (saved, sent) => {
      setField((f) => ({
        text: same(f.text, sent) ? saved : f.text,
        stored: saved,
      }));
    },
  };
}

/**
 * A form's fields once a save answers: one typed in since the save began keeps the
 * typing, and the rest take what was stored.
 *
 * @param now The form as it stands.
 * @param sent What was sent.
 * @param saved What the backend stored.
 */
export function fieldsAfterSave<T extends object>(
  now: T,
  sent: T,
  saved: T,
): T {
  const next = { ...saved };
  for (const key of Object.keys(saved) as (keyof T)[])
    if (now[key] !== sent[key]) next[key] = now[key];
  return next;
}
