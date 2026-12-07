import { createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Modal } from "./Modal";
import { Button } from "./Button";
import { ExpandableText } from "./ExpandableText";
import { Input } from "./Input";
import { Stack } from "../primitives/Stack";
import { Text } from "../primitives/Text";

export type ConfirmTone = "alert" | "default";

export interface ConfirmOptions {
  title: string;
  /** Body line; defaults to "This action cannot be undone." */
  detail?: string;
  confirmLabel?: string;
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

function open(
  opts: ConfirmOptions & { alternateLabel?: string },
): Promise<ConfirmChoice> {
  return new Promise((resolve) => {
    setCurrent((prev) => {
      prev?.resolve("cancel"); // supersede any open dialog as cancelled
      return { alternateLabel: "", ...opts, resolve };
    });
  });
}

/** Await a user's confirmation before a dangerous action:
 *  `if (await confirm({ title: "Delete report?", tone: "alert" })) remove();`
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

function settle(choice: ConfirmChoice): void {
  const c = current();
  if (!c) return;
  setCurrent(null);
  setTyped("");
  c.resolve(choice);
}

/** Held beside `current` so a new dialog can't inherit the previous one's progress. */
const [typed, setTyped] = createSignal("");

const gated = (): boolean => {
  const want = current()?.requireText;
  return want !== undefined && typed() !== want;
};

/** The single confirmation dialog outlet. Mount once at the root. */
export function ConfirmHost(): JSX.Element {
  return (
    <Modal
      open={current() !== null}
      onClose={() => settle("cancel")}
      title={current()?.title}
      footer={
        <>
          <Button variant="ghost" onClick={() => settle("cancel")}>
            {current()?.cancelLabel ?? "Cancel"}
          </Button>
          <Show when={current()?.alternateLabel}>
            {(label) => (
              <Button variant="default" onClick={() => settle("alternate")}>
                {label()}
              </Button>
            )}
          </Show>
          <Button
            variant={current()?.tone === "alert" ? "danger" : "primary"}
            disabled={gated()}
            onClick={() => settle("confirm")}
          >
            {current()?.confirmLabel ?? "Confirm"}
          </Button>
        </>
      }
    >
      <Stack gap={3}>
        <Text tone="dim">
          {current()?.detail ?? "This action cannot be undone."}
        </Text>
        <Show when={current()?.quote}>
          {(quote) => <ExpandableText text={quote()} limit={600} />}
        </Show>
        {current()?.content?.()}
        <Show when={current()?.requireText}>
          {(word) => (
            <Input
              label={`Type ${word()} to confirm`}
              value={typed()}
              onInput={(e) => setTyped(e.currentTarget.value)}
              autocomplete="off"
              spellcheck={false}
            />
          )}
        </Show>
      </Stack>
    </Modal>
  );
}
