import { createEffect, onFlush, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Modal } from "./Modal";
import { Button } from "./Button";
import { ExpandableText } from "./ExpandableText";
import { Input } from "./Input";
import { Stack } from "../primitives/Stack";
import { Text } from "../primitives/Text";
import {
  current,
  enterConfirms,
  gated,
  lapsed,
  setTyped,
  settle,
  typed,
} from "./confirmState";

/** The single confirmation dialog outlet. Mount once at the root. */
export function ConfirmHost(): JSX.Element {
  const alert = () => current()?.tone === "alert";
  // Enter presses the focused button, so focus never starts on a destructive one.
  const focusCancel = () => alert() && !current()?.requireText;
  const focusConfirm = () => !alert() && !current()?.requireText;
  createEffect(lapsed, (over) => {
    if (over) onFlush(() => settle("cancel"));
  });

  return (
    <Modal
      open={current() !== null && !lapsed()}
      dirty={false}
      onClose={() => settle("cancel")}
      onSubmit={() => {
        if (enterConfirms()) settle("confirm");
      }}
      title={current()?.title}
      footer={
        <>
          <Button
            variant="ghost"
            autofocus={focusCancel()}
            onClick={() => settle("cancel")}
          >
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
            variant={alert() ? "danger" : "primary"}
            autofocus={focusConfirm()}
            disabled={gated()}
            onClick={() => settle("confirm")}
          >
            {current()?.confirmLabel}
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
              autofocus
              spellcheck={false}
            />
          )}
        </Show>
      </Stack>
    </Modal>
  );
}
