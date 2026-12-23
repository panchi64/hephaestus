import { createEffect, createSignal, onCleanup, type Accessor } from "solid-js";

/** One save, from the form that sent it. */
export interface SentForm {
  /** That form is still the one open. Close, clear or write into the form only then: by the
   *  time the answer comes it can have been cancelled, and opened again with something else
   *  typed in it. */
  here: () => boolean;
  /** Call in a `finally`: the save has been answered. */
  done: () => void;
}

export interface FormSave {
  /** The form on screen has a save in flight. */
  saving: Accessor<boolean>;
  /** Begins a save, or returns null when this form already has one in flight. */
  start: () => SentForm | null;
}

/**
 * The save of a form that closes or clears once it succeeds.
 *
 * @param opened What the form is open on, or a falsy value while closed. Each change is
 *   another opening. Leave it out for a form mounted only while open.
 */
export function createFormSave(
  opened: Accessor<unknown> = () => true,
): FormSave {
  const [saving, setSaving] = createSignal(false);
  let opening = 0;
  // A plain copy, since a second press can come before the signal's write is read.
  let claimed = false;
  const renew = (): void => {
    opening += 1;
    claimed = false;
  };
  createEffect(opened, () => {
    renew();
    setSaving(false);
  });
  onCleanup(renew);

  return {
    saving,
    start: () => {
      if (claimed) return null;
      claimed = true;
      setSaving(true);
      const sentFrom = opening;
      const here = (): boolean => opening === sentFrom;
      return {
        here,
        done: () => {
          if (!here()) return;
          claimed = false;
          setSaving(false);
        },
      };
    },
  };
}
