/** Side-by-side compare: two chat streams, each pinned to its own model, sent the same
 *  prompt. The pane conversations are created ephemeral, which the backend keeps out of
 *  the chat listing. */

import {
  createEffect,
  createMemo,
  createSignal,
  onCleanup,
  type Accessor,
} from "solid-js";
import { createChatStream } from "~/features/chat";
import {
  effectiveSelection,
  modelGroups,
  sameSelection,
  type ModelSelection,
} from "~/lib/stores/models";
import { discardThread } from "./discardThread";

export interface ComparePane {
  /** The model this pane's turns run on — locally owned, not the global picker. */
  selection: Accessor<ModelSelection | null>;
  setSelection: (sel: ModelSelection | null) => void;
  /** The ephemeral conversation this pane is bound to; null until the first send. */
  conversationId: Accessor<string | null>;
  /** The live chat stream — one backend Run per turn. */
  stream: ReturnType<typeof createChatStream>;
  /** Send a turn on this pane, tracking it so teardown can await it settling. */
  send: (text: string, attachmentIds?: string[]) => void;
  /** Cancel and return to a fresh ephemeral conversation (keeps the model pick). */
  reset: () => void;
}

export interface CompareController {
  panes: readonly [ComparePane, ComparePane];
  /** Fan the prompt to both panes — one message, two models. */
  send: (text: string, attachmentIds?: string[]) => void;
  /** Cancel both in-flight runs. */
  cancel: () => Promise<void>;
  /** Clear both transcripts and start fresh conversations (models kept). */
  reset: () => void;
  /** True while either pane is streaming. */
  sending: Accessor<boolean>;
  /** True once both panes have a model selected (a send is possible). */
  ready: Accessor<boolean>;
  /** True once either pane has produced a turn (a comparison is underway). */
  started: Accessor<boolean>;
}

/** Every selectable model across all endpoints, flattened — the pool the pane
 *  defaults draw from before the operator picks. */
function flatChoices(): ModelSelection[] {
  return modelGroups().flatMap((g) =>
    g.choices.map((c) => ({ endpointId: c.endpointId, model: c.model })),
  );
}

/** One pane: its own model pick and a chat stream bound to a fresh ephemeral conversation. */
function createComparePane(
  defaultSelection: () => ModelSelection | null,
): ComparePane {
  const [selection, setSelectionRaw] = createSignal<ModelSelection | null>(
    null,
  );
  // The default lands late, once models are discovered, and follows the global picker. After
  // a pick or a send it must not swap this pane's model.
  let committed = false;
  createEffect(defaultSelection, (def) => {
    if (!committed && def) setSelectionRaw(def);
  });
  const setSelection = (sel: ModelSelection | null) => {
    committed = true;
    setSelectionRaw(sel);
  };

  const [conversationId, setConversationId] = createSignal<string | null>(null);
  const stream = createChatStream(() => undefined, conversationId, {
    ephemeral: true,
    selection,
    onConversationStarted: setConversationId,
  });

  // A first turn's conversation id is adopted only as its run ends, so a teardown waits for
  // this or it would miss the id, or be bound to the deleted thread again.
  let inflight: Promise<unknown> | null = null;
  const send = (text: string, attachmentIds?: string[]) => {
    committed = true; // sending locks the pane's model for this comparison
    inflight = stream.send(text, attachmentIds).finally(() => {
      inflight = null;
    });
  };

  const teardown = async () => {
    await stream.cancel();
    if (inflight) await inflight.catch(() => {});
    const id = conversationId();
    setConversationId(null);
    if (id) await discardThread(id);
  };

  const reset = () => void teardown();
  // Leaving the compare surface discards its scratch threads too. Disposal may not
  // write the pane's signals, so this skips `stream.cancel()`; the drive's own cleanup
  // aborts the reader. Only a hard tab-close can't be caught.
  const discardOnLeave = async () => {
    if (inflight) await inflight.catch(() => {});
    // The stream's id, not the pane's: a first turn's never reaches the pane once it is gone.
    const id = stream.conversationId();
    if (id) await discardThread(id);
  };
  onCleanup(() => void discardOnLeave());

  return { selection, setSelection, conversationId, stream, send, reset };
}

export function createCompareController(): CompareController {
  const choices = createMemo(flatChoices);
  // Pane A defaults to the operator's active model; pane B to the first model
  // that differs from A, so the two panes start on distinct models when possible.
  const defaultA = createMemo<ModelSelection | null>(
    () => effectiveSelection() ?? choices()[0] ?? null,
  );
  const defaultB = createMemo<ModelSelection | null>(() => {
    const all = choices();
    const a = defaultA();
    return all.find((c) => !sameSelection(c, a)) ?? a ?? null;
  });

  const paneA = createComparePane(defaultA);
  const paneB = createComparePane(defaultB);
  const panes = [paneA, paneB] as const;

  const send = (text: string, attachmentIds?: string[]) => {
    if (!text.trim() && !(attachmentIds && attachmentIds.length)) return;
    for (const p of panes) p.send(text, attachmentIds);
  };
  const cancel = () =>
    Promise.all(panes.map((p) => p.stream.cancel())).then(() => undefined);
  const reset = () => {
    for (const p of panes) p.reset();
  };

  const sending = createMemo(() => panes.some((p) => p.stream.sending()));
  const ready = createMemo(() => panes.every((p) => p.selection() !== null));
  const started = createMemo(() =>
    panes.some((p) => p.stream.messages.length > 0),
  );

  return { panes, send, cancel, reset, sending, ready, started };
}
