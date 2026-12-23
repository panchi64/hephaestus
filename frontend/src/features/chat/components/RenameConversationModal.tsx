import { createEffect, createSignal } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  discardThen,
  Input,
  Modal,
  SavingFields,
  Stack,
  toast,
} from "~/ui";
import { createFormSave } from "~/lib/createFormSave";
import { couldnt } from "../couldnt";
import { renameConversation } from "../data";
import { threadToast, whileShown } from "../whileShown";

interface RenameTarget {
  id: string;
  title: string;
}

export interface RenameConversation {
  /** Open the dialog for one thread. It stays that thread's, whichever one the page moves
   *  to behind it. */
  open: (target: RenameTarget) => void;
  /** The dialog itself; place it once, anywhere in the caller's tree. */
  element: JSX.Element;
}

/** Renaming a thread: the opener for a menu item, and the dialog it opens. */
export function createRenameConversation(): RenameConversation {
  const [target, setTarget] = createSignal<RenameTarget | null>(null);
  const [value, setValue] = createSignal("");
  const saves = createFormSave(target);
  const close = (): void => {
    setTarget(null);
    setValue("");
  };
  const changed = (): boolean => {
    const thread = target();
    return thread !== null && value().trim() !== thread.title;
  };
  const ready = () => changed() && value().trim() !== "" && !saves.saving();

  // The lock takes a private thread's title off the screen, and the dialog holds it.
  createEffect(
    () => {
      const thread = target();
      return thread !== null && !whileShown(thread.id)();
    },
    (hidden) => {
      if (hidden) close();
    },
  );

  const submit = async (): Promise<void> => {
    const thread = target();
    if (!thread || !ready()) return;
    const sent = saves.start();
    if (!sent) return;
    try {
      await renameConversation(thread.id, value().trim());
      if (sent.here()) close();
      toast.success("Thread renamed");
    } catch (err) {
      threadToast(thread.id).error(couldnt("rename the thread", err));
    } finally {
      sent.done();
    }
  };

  return {
    open: (thread) => {
      setTarget(thread);
      setValue(thread.title);
    },
    element: (
      <Modal
        open={target() !== null}
        onClose={close}
        dirty={changed()}
        onSubmit={() => void submit()}
        title="Rename thread"
      >
        <Stack gap={3}>
          <SavingFields saving={saves.saving()}>
            <Input
              label="Title"
              autofocus
              value={value()}
              onInput={(e) => setValue(e.currentTarget.value)}
              placeholder="Thread title"
            />
          </SavingFields>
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
              pending={saves.saving()}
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
