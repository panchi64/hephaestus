import { createEffect } from "solid-js";
import type { JSX } from "@solidjs/web";

export interface SavingFieldsProps {
  /** A save of these fields is in flight. */
  saving: boolean;
  children: JSX.Element;
}

/** The fields of a form that closes or clears once saved. They take no input while the save
 *  runs, so nothing typed meanwhile goes with the form. If the form stays, focus returns to
 *  the field it was in. Wraps the fields alone: Cancel stays live. */
export function SavingFields(props: SavingFieldsProps): JSX.Element {
  let last: HTMLElement | undefined;
  createEffect(
    () => props.saving,
    (saving) => {
      if (saving || !last?.isConnected) return;
      const active = document.activeElement;
      if (!active || active === document.body) last.focus();
    },
    { defer: true },
  );
  return (
    <fieldset
      disabled={props.saving}
      class="contents"
      onFocusIn={(e) => {
        last = e.target as HTMLElement;
      }}
    >
      {props.children}
    </fieldset>
  );
}
