/**
 * Editing a message that is still queued on a live run, shared by the queued bubble, the
 * dock's row and the composer's recall. State only; two rules:
 *
 *   1. Take the hold before the first keystroke. The race is with the inbox's next
 *      delivery, which can inject the message before anything is typed.
 *   2. Release it on every way out: saved, cancelled or unmounted. A forgotten hold stalls
 *      the queue with nothing on screen to explain it.
 */

import { createSignal, onCleanup, type Accessor } from "solid-js";
import { beingWithdrawn, handToWithdrawal } from "./queuedWithdrawals";

export interface QueuedEditDeps {
  /** The backend id of the queued message, or `undefined` for a message that is not
   *  queued — a delivered turn being re-asked has no queue entry to hold. */
  messageId: Accessor<string | undefined>;
  /** Whether it is still queued *right now*. Read at the moment of each act rather than
   *  captured, because a message can be injected while its editor is open. */
  queued: Accessor<boolean>;
  /** The text the editor opens on. */
  initial: Accessor<string>;
  /** Commit. Called with the trimmed text, never with an empty one. */
  onSave: (text: string) => void;
  /** Ask the run to hold this message back, or to stop. */
  onHold?: (held: boolean) => void;
  /** Called as the editor opens, for where its text goes if it is taken off screen with
   *  changes in it: the thread can be another one by then. */
  returnTo?: () => (text: string) => void;
}

export interface QueuedEdit {
  editing: Accessor<boolean>;
  draft: Accessor<string>;
  /** Something other than what the message says is typed. */
  changed: Accessor<boolean>;
  /** A keystroke. */
  write: (text: string) => void;
  start: () => void;
  /** Leave without committing — and leave the queue moving again. */
  cancel: () => void;
  save: () => void;
}

export function createQueuedEdit(deps: QueuedEditDeps): QueuedEdit {
  const [editing, setEditing] = createSignal(false);
  const [draft, setDraft] = createSignal("");
  // A plain copy, since a save can come in the same tick as the keystroke before it.
  let written = "";
  const [opened, setOpened] = createSignal("");
  let from = "";
  // Read as the editor opens, since the message can be gone by the time it closes.
  let editingId: string | undefined;
  let giveBack: ((text: string) => void) | undefined;
  let holding = false;

  const write = (text: string): void => {
    written = text;
    setDraft(text);
  };

  // Owed for every hold taken, even once the message has left this client's inbox: that is
  // also what a switch of thread looks like, and there the backend still holds it.
  const release = (): void => {
    if (!holding) return;
    holding = false;
    deps.onHold?.(false);
  };

  const close = (): void => {
    setEditing(false);
    giveBack = undefined;
    release();
  };

  const start = (): void => {
    from = deps.initial();
    setOpened(from);
    write(from);
    giveBack = deps.returnTo?.();
    editingId = deps.messageId();
    setEditing(true);
    if (!editingId || !deps.queued() || beingWithdrawn(editingId)) return;
    holding = true;
    deps.onHold?.(true);
  };

  const save = (): void => {
    const text = written.trim();
    if (text && !handToWithdrawal(editingId, text)) deps.onSave(text);
    close();
  };

  // Disposal may not write the editor's own signals, and nothing reads them after it.
  onCleanup(() => {
    release();
    const typed = written.trim();
    const back = giveBack;
    if (!back || !typed || typed === from.trim()) return;
    if (handToWithdrawal(editingId, typed)) return;
    // A microtask later the composer going with this editor has let go of its draft.
    queueMicrotask(() => back(typed));
  });

  return {
    editing,
    draft,
    changed: () => editing() && draft().trim() !== opened().trim(),
    write,
    start,
    cancel: close,
    save,
  };
}
