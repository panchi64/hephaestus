import { createEffect, untrack, type Accessor, type Setter } from "solid-js";
import { focusUncovered } from "../../overlayStack";
import { loadDraft, saveDraft } from "./composerDraft";
import type { ComposerProps } from "./types";

/**
 * The draft's life around the field: loaded and persisted per `storageKey`, the field
 * focused on mount, on a conversation switch and when it re-enables, and a caller's
 * prefill folded in. `text` is the composer's own signal — this only wires effects to it.
 */
export function createComposerDraft(
  props: ComposerProps,
  text: Accessor<string>,
  setText: Setter<string>,
  field: () => HTMLTextAreaElement | undefined,
): void {
  // The key whose draft `text` holds. Written only by the load below, so a key change
  // never writes the outgoing draft under the incoming key.
  let loadedKey: string | undefined;

  createEffect(
    () => props.storageKey,
    (key) => {
      loadedKey = key;
      setText(key ? loadDraft(key) : "");
    },
  );

  createEffect(
    () => text(),
    (value) => {
      if (loadedKey) saveDraft(loadedKey, value);
      untrack(() => props.onText?.(value));
    },
  );

  // On mount and on each new key; `autofocus` changing alone never takes focus.
  createEffect(
    () => ({ key: props.storageKey, autofocus: props.autofocus }),
    ({ key, autofocus }, prev) => {
      if (prev && prev.key === key) return;
      if (autofocus) focusUncovered(field);
    },
  );

  // A finished run re-enables the field, and only that edge takes focus back.
  createEffect(
    () => ({ disabled: props.disabled ?? false, autofocus: props.autofocus }),
    ({ disabled, autofocus }, was) => {
      if (was?.disabled === true && !disabled && autofocus)
        focusUncovered(field);
    },
  );

  // Apply a caller-provided prefill (restored undelivered text): append below
  // any current draft, hand focus back, and acknowledge so the caller clears it.
  createEffect(
    () => props.prefill,
    (incoming) => {
      if (!incoming) return;
      setText((current) => (current ? `${current}\n${incoming}` : incoming));
      props.onPrefillConsumed?.();
      focusUncovered(field);
    },
  );
}
