/** The chat model: a local echo of the backend's `main` binding, its one source, and
 *  what the pickers and composers read off it. */

import { createEffect, createMemo, createRoot, createSignal } from "solid-js";
import { sendBlocker } from "../sendGate";
import { endpointById, providerById } from "./catalog";
import { modelGroups } from "./discovery";
import { rolesListing } from "./roles";
import { encodeModelValue, type ModelSelection } from "./selection";
import type { ModelEndpoint, RoleBindings } from "./wire";

// An implicit `main` counts too: it is what a turn would run on. `main` is
// single-endpoint, so the head is the whole chain.
function mainSelectionOf(
  roles: RoleBindings | undefined,
): ModelSelection | null {
  const main = roles?.main;
  const endpointId = main?.endpointIds?.[0];
  return endpointId && main?.model ? { endpointId, model: main.model } : null;
}

const store = createRoot(() => {
  const [selection, setSelection] = createSignal<ModelSelection | null>(null);
  // Only a landed read reconciles, so a refetch doesn't clobber an optimistic pick.
  createEffect(rolesListing, (bindings) => {
    if (bindings) setSelection(mainSelectionOf(bindings));
  });

  // Every discovered model, plus the selection when discovery doesn't list it: the
  // Combobox would otherwise show "No model" for a model the backend will run.
  const groups = createMemo(() => {
    const out = modelGroups().map((g) => ({
      label: g.endpointName,
      options: g.choices.map((c) => ({
        value: encodeModelValue(c),
        label: c.model,
      })),
    }));
    const sel = selection();
    if (!sel) return out;
    const value = encodeModelValue(sel);
    if (out.some((g) => g.options.some((o) => o.value === value))) return out;
    const endpoint = endpointById(sel.endpointId);
    const group = out.find((g) => g.label === endpoint?.name);
    if (group) group.options = [...group.options, { value, label: sel.model }];
    else
      out.push({
        label: endpoint?.name ?? "Selected",
        options: [{ value, label: sel.model }],
      });
    return out;
  });

  return { selection, setSelection, groups };
});

/** The operator's pick, or null before one is known. */
export const selectedModel = store.selection;

/** Moves the local echo only; `setSelectedModel` persists a pick. */
export const echoSelection = store.setSelection;

/** The discovered models shaped for a grouped picker (`~/ui` Combobox). */
export function modelPickerGroups(): {
  label: string;
  options: { value: string; label: string }[];
}[] {
  return store.groups();
}

/** The model a turn runs on: the `main` binding's, never a guess from discovery. */
export function effectiveSelection(): ModelSelection | null {
  return store.selection();
}

/** The endpoint backing the effective pick, or null before one is known. */
export function effectiveEndpoint(): ModelEndpoint | null {
  return endpointById(store.selection()?.endpointId) ?? null;
}

/** Whether the effective pick's endpoint reads an effort level. */
export function effectiveUsesEffort(): boolean {
  return providerById(effectiveEndpoint()?.provider)?.usesEffort ?? false;
}

/** The composite value the picker should show as active. */
export function effectiveValue(): string {
  const sel = store.selection();
  return sel ? encodeModelValue(sel) : "";
}

/** The model id to display (or "" when nothing is configured). */
export function selectedModelLabel(): string {
  return store.selection()?.model ?? "";
}

/** The window the active pick runs under, or null. Read off the `main` binding (a window
 *  belongs to the (endpoint, model) pair), and off the settled copy, so a pick never
 *  holds the chat screen's boundary while the bindings refetch. */
export function effectiveContextWindow(): number | null {
  return rolesListing()?.main?.contextWindow ?? null;
}

/** `sendBlocker` applied to the live selection. */
export function sendBlockedReason(): string | null {
  return sendBlocker(store.selection() !== null, effectiveContextWindow());
}
