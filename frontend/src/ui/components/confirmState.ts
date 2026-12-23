import { createSignal } from "solid-js";
import type { JSX } from "@solidjs/web";

export type ConfirmTone = "alert" | "default";

export interface ConfirmOptions {
  title: string;
  /** Body line; defaults to "This action cannot be undone." */
  detail?: string;
  /** The verb of the button that asked ("Delete", "Remove"). */
  confirmLabel: string;
  cancelLabel?: string;
  /** alert => danger confirm button (destructive). default => primary. */
  tone?: ConfirmTone;
  /** The confirm button stays disabled until the operator types this word exactly.
   *  Only for actions where a mis-click is unrecoverable; routine use trains the reflex it interrupts. */
  requireText?: string;
  /** Rendered under the detail line, for a body the plain sentence cannot carry. */
  content?: () => JSX.Element;
  /** Text the operator is asked about in full, such as a message a plugin would send,
   *  shown under the detail and expandable when long. */
  quote?: string;
  /** Reactive. The question is cancelled once this is false, for one that names something
   *  a lock can hide while it is open. */
  during?: () => boolean;
}

export type ConfirmChoice = "confirm" | "alternate" | "cancel";

/** A dialog with a third way out, between confirming and cancelling. */
export interface ChooseOptions extends ConfirmOptions {
  /** The middle button: go on without what the confirm button does. */
  alternateLabel: string;
}

interface ConfirmState extends ChooseOptions {
  resolve: (choice: ConfirmChoice) => void;
}

const [current, setCurrent] = createSignal<ConfirmState | null>(null);

/** Held beside `current` so a new dialog can't inherit the previous one's progress. */
const [typed, setTyped] = createSignal("");

export { current, typed, setTyped };

function open(
  opts: ConfirmOptions & { alternateLabel?: string },
): Promise<ConfirmChoice> {
  return new Promise((resolve) => {
    setTyped("");
    setCurrent((prev) => {
      prev?.resolve("cancel"); // supersede any open dialog as cancelled
      return { alternateLabel: "", ...opts, resolve };
    });
  });
}

/** Await a user's confirmation before a dangerous action:
 *  `if (await confirm({ title: "Delete report?", confirmLabel: "Delete", tone: "alert" })) remove();`
 *  Cancel, the X, the backdrop, and Escape all resolve `false`.
 *  Render <ConfirmHost/> once at the app root. */
export async function confirm(opts: ConfirmOptions): Promise<boolean> {
  return (await open(opts)) === "confirm";
}

/** Like `confirm`, with a middle choice. Cancel, the X, the backdrop and Escape resolve
 *  `"cancel"`. */
export function choose(opts: ChooseOptions): Promise<ConfirmChoice> {
  return open(opts);
}

export function settle(choice: ConfirmChoice): void {
  const c = current();
  if (!c) return;
  setCurrent(null);
  setTyped("");
  c.resolve(choice);
}

/** The open question's `during` has turned false. */
export const lapsed = (): boolean => current()?.during?.() === false;

/** The confirm button is waiting for the required word. */
export const gated = (): boolean => {
  const want = current()?.requireText;
  return want !== undefined && typed() !== want;
};

/** Whether the keyboard may confirm. A destructive action needs its button pressed or its
 *  word typed, since Enter is the reflex the dialog is there to interrupt. */
export const enterConfirms = (): boolean => {
  const c = current();
  if (!c) return false;
  return c.requireText !== undefined ? !gated() : c.tone !== "alert";
};
