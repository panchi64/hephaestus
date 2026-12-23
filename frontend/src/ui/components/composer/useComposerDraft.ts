import { createEffect, type Accessor, type Setter } from "solid-js";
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

  // Load the draft for the active key — runs on mount and whenever the key
  // changes (e.g. switching conversations). This effect is the sole owner of
  // key transitions: it swaps `text` to the incoming key's draft.
  createEffect(
    () => props.storageKey,
    (key) => {
      loadedKey = key;
      setText(key ? loadDraft(key) : "");
    },
  );

  // Persist edits back to the key they were loaded under.
  createEffect(
    () => text(),
    (value) => {
      if (loadedKey) saveDraft(loadedKey, value);
    },
  );

  // Focus the field on mount and again whenever the active conversation changes
  // (the key transition), so a freshly opened or newly started chat is ready to
  // type into without a click. Only opted-in callers grab focus, and `autofocus`
  // changing alone never does.
  createEffect(
    () => ({ key: props.storageKey, autofocus: props.autofocus }),
    ({ key, autofocus }, prev) => {
      if (prev && prev.key === key) return;
      if (autofocus) focusUncovered(field);
    },
  );

  // Re-focus when the field re-enables after a run finishes (disabled true →
  // false), so the conversation continues without a click. Gated on `autofocus`
  // — same opt-in as the mount/switch focus above — and only on the enabling
  // edge, so an idle field toggling for any other reason doesn't grab focus.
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
