import { createSignal } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  discardThen,
  errorText,
  Input,
  Modal,
  Row,
  SavingFields,
  Stack,
  Text,
} from "~/ui";
import { createFormSave } from "~/lib/createFormSave";
import { createLabel, renameLabel } from "../data";
import { nameProblem } from "../labels";
import type { EmailLabel } from "../model";

/** Names a new label, or renames one. Mounted only while open. */
export function LabelDialog(props: {
  accountId: string;
  labels: EmailLabel[];
  /** The label to rename; a new one without it. */
  label?: EmailLabel;
  /** The label as the mail service now has it. */
  onSaved: (label: EmailLabel) => void;
  onClose: () => void;
}): JSX.Element {
  const [typed, setTyped] = createSignal<string>();
  const [failure, setFailure] = createSignal("");
  const saves = createFormSave();

  const name = () => typed() ?? props.label?.name ?? "";
  const dirty = () => name() !== (props.label?.name ?? "");
  const problem = () => nameProblem(name(), props.labels, props.label);
  const canSave = () => dirty() && name().trim() !== "" && problem() === "";

  const submit = async (): Promise<void> => {
    if (!canSave()) return;
    const { accountId, label, onSaved, onClose } = props;
    const wanted = name().trim();
    const sent = saves.start();
    if (!sent) return;
    setFailure("");
    try {
      const saved = label
        ? await renameLabel(accountId, label.id, wanted)
        : await createLabel(accountId, wanted);
      onSaved(saved);
      if (sent.here()) onClose();
    } catch (err) {
      if (sent.here()) setFailure(`Couldn't save: ${errorText(err)}`);
    } finally {
      sent.done();
    }
  };

  return (
    <Modal
      open
      onClose={props.onClose}
      dirty={dirty()}
      onSubmit={() => void submit()}
      title={props.label ? "Rename label" : "New label"}
      footer={
        <Row gap={2}>
          <Button
            variant="ghost"
            onClick={() => void discardThen(dirty(), props.onClose)}
          >
            Cancel
          </Button>
          <Button
            variant="primary"
            pending={saves.saving()}
            pendingLabel="Saving"
            disabled={!canSave()}
            onClick={() => void submit()}
          >
            {props.label ? "Rename" : "Create"}
          </Button>
        </Row>
      }
    >
      <Stack gap={4}>
        <SavingFields saving={saves.saving()}>
          <Input
            label="Name"
            autofocus
            autocomplete="off"
            value={name()}
            invalid={problem() !== ""}
            hint={problem() || undefined}
            onInput={(e) => setTyped(e.currentTarget.value)}
          />
        </SavingFields>
        <Text variant="caption" tone="alert" as="p" role="alert">
          {failure()}
        </Text>
      </Stack>
    </Modal>
  );
}
