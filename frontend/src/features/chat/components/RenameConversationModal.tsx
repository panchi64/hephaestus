import { createSignal } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, discardThen, Input, Modal, Stack, toast } from "~/ui";
import { couldnt } from "../couldnt";
import { renameConversation } from "../data";

export interface RenameConversation {
  /** Open the dialog, seeded with the thread's current title. */
  open: () => void;
  /** The dialog itself; place it once, anywhere in the caller's tree. */
  element: JSX.Element;
}

/** Renaming a thread: the opener for a menu item, and the dialog it opens. */
export function createRenameConversation(source: {
  conversationId: () => string | null;
  currentTitle: () => string | undefined;
}): RenameConversation {
  const [isOpen, setIsOpen] = createSignal(false);
  const [was, setWas] = createSignal("");
  const [value, setValue] = createSignal("");
  const [saving, setSaving] = createSignal(false);
  const close = () => setIsOpen(false);
  const changed = () => value().trim() !== was();
  const ready = () => changed() && value().trim() !== "" && !saving();

  const submit = async (): Promise<void> => {
    const id = source.conversationId();
    if (!id || !ready()) return;
    setSaving(true);
    try {
      await renameConversation(id, value().trim());
      close();
      toast.success("Thread renamed");
    } catch (err) {
      toast.error(couldnt("rename the thread", err));
    } finally {
      setSaving(false);
    }
  };

  return {
    open: () => {
      const title = source.currentTitle() ?? "";
      setWas(title);
      setValue(title);
      setIsOpen(true);
    },
    element: (
      <Modal
        open={isOpen()}
        onClose={close}
        dirty={changed()}
        onSubmit={() => void submit()}
        title="Rename thread"
      >
        <Stack gap={3}>
          <Input
            label="Title"
            autofocus
            value={value()}
            onInput={(e) => setValue(e.currentTarget.value)}
            placeholder="Thread title"
          />
          <div class="flex justify-end gap-2">
            <Button
              variant="ghost"
              onClick={() => void discardThen(changed(), close)}
            >
              Cancel
            </Button>
            <Button
              variant="primary"
              disabled={!ready()}
              pending={saving()}
              onClick={() => void submit()}
            >
              Rename
            </Button>
          </div>
        </Stack>
      </Modal>
    ),
  };
}
