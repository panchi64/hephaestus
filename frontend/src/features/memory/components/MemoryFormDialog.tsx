import { createSignal } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  Checkbox,
  discardThen,
  errorText,
  Input,
  Modal,
  SavingFields,
  Stack,
  Textarea,
  toast,
} from "~/ui";
import { createFormSave } from "~/lib/createFormSave";
import { addMemory, updateMemory } from "../data";
import type { Memory } from "../model";

/** Add a memory, or edit `memory` when given one. Mounted only while open. */
export function MemoryFormDialog(props: {
  memory: Memory | null;
  onClose: () => void;
}): JSX.Element {
  const [content, setContent] = createSignal(() => props.memory?.content ?? "");
  const [description, setDescription] = createSignal(
    () => props.memory?.description ?? "",
  );
  const [pinned, setPinned] = createSignal(() => props.memory?.pinned ?? false);
  const saves = createFormSave();

  const dirty = () =>
    content() !== (props.memory?.content ?? "") ||
    description() !== (props.memory?.description ?? "") ||
    pinned() !== (props.memory?.pinned ?? false);
  const canSave = () => content().trim() !== "" && dirty() && !saves.saving();

  const save = async () => {
    if (!canSave()) return;
    const fields = {
      content: content().trim(),
      description: description().trim(),
      pinned: pinned(),
    };
    const target = props.memory;
    const sent = saves.start();
    if (!sent) return;
    try {
      if (target) await updateMemory(target.id, fields);
      else await addMemory(fields);
      toast.success(target ? "Memory updated" : "Memory added");
      if (sent.here()) props.onClose();
    } catch (err) {
      toast.error(`Couldn't save the memory: ${errorText(err)}`);
    } finally {
      sent.done();
    }
  };

  return (
    <Modal
      open
      onClose={props.onClose}
      dirty={dirty()}
      onSubmit={() => void save()}
      title={props.memory ? "Edit memory" : "Add memory"}
    >
      <Stack gap={3}>
        <SavingFields saving={saves.saving()}>
          <Input
            label="Description"
            value={description()}
            onInput={(e) => setDescription(e.currentTarget.value)}
            placeholder="One line saying what this is, e.g. How to address me"
          />
          <Textarea
            label="Content"
            value={content()}
            onInput={(e) => setContent(e.currentTarget.value)}
            placeholder="A fact, preference, or piece of context to remember…"
            rows={5}
          />
          <Checkbox
            label="Pinned: Talos always sees this"
            checked={pinned()}
            onChange={setPinned}
          />
        </SavingFields>
        <div class="flex justify-end gap-2">
          <Button
            variant="ghost"
            onClick={() => void discardThen(dirty(), props.onClose)}
          >
            Cancel
          </Button>
          <Button
            variant="primary"
            disabled={!canSave()}
            onClick={() => void save()}
          >
            {saves.saving() ? "Saving…" : "Save"}
          </Button>
        </div>
      </Stack>
    </Modal>
  );
}
