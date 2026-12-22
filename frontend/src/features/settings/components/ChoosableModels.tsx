import { createSignal, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  Chip,
  Combobox,
  errorText,
  Input,
  Resource,
  Row,
  Stack,
  Text,
  toast,
  useUnsavedGuard,
} from "~/ui";
import {
  decodeModelValue,
  endpointsListing,
  modelPickerGroups,
} from "~/lib/stores/models";
import {
  refreshChoosableModels,
  saveChoosableModels,
  useChoosableModels,
} from "../data";
import { createDraft } from "../createDraft";
import {
  CHOOSABLE_NOTE_MAX,
  choosableKey,
  type ChoosableModel,
} from "../model";

type Entry = Pick<ChoosableModel, "endpointId" | "model" | "note">;

const save = async (next: readonly Entry[]): Promise<boolean> => {
  try {
    await saveChoosableModels(next);
    return true;
  } catch (e) {
    toast.error(`Couldn't save the list of models. ${errorText(e)}`);
    return false;
  }
};

/** The models Talos may pick for a sub-agent that has no model of its own. Empty by
 *  default, so only a model the operator listed here can ever be chosen. */
export function ChoosableModels(): JSX.Element {
  const list = useChoosableModels();
  return (
    <Stack gap={2}>
      <Text variant="label" tone="dim">
        Models sub-agents may use
      </Text>
      <Text variant="caption" tone="dim">
        For a sub-agent with no model of its own, Talos may pick one of these by
        its note. With none listed, every sub-agent runs on its default.
      </Text>
      <Resource
        data={list}
        errorMessage="Couldn't read the list of models"
        onRetry={refreshChoosableModels}
      >
        {(entries) => <ChoosableList entries={entries()} />}
      </Resource>
    </Stack>
  );
}

function ChoosableList(props: { entries: ChoosableModel[] }): JSX.Element {
  const [picked, setPicked] = createSignal("");
  const [note, setNote] = createSignal("");
  useUnsavedGuard(() => note().trim() !== "");

  const add = async (): Promise<void> => {
    const sel = decodeModelValue(picked());
    if (!sel) return;
    const entry = {
      endpointId: sel.endpointId,
      model: sel.model,
      note: note().trim(),
    };
    if (await save([...props.entries, entry])) {
      setPicked("");
      setNote("");
    }
  };

  const remove = async (target: ChoosableModel): Promise<void> => {
    const before = props.entries;
    if (await save(before.filter((e) => e !== target)))
      toast.success(`Removed ${target.model}.`, {
        action: { label: "Undo", onClick: () => void save(before) },
      });
  };

  const editNote = (target: ChoosableModel, text: string): Promise<boolean> =>
    save(props.entries.map((e) => (e === target ? { ...e, note: text } : e)));

  return (
    <>
      <For each={props.entries} keyed={choosableKey}>
        {(entry) => (
          <ChoosableRow
            entry={entry()}
            onSaveNote={(text) => editNote(entry(), text)}
            onRemove={() => void remove(entry())}
          />
        )}
      </For>
      <Row gap={2} align="center" class="flex-wrap">
        <Combobox
          groups={modelPickerGroups()}
          value={picked()}
          onChange={setPicked}
          placeholder="Add a model"
          searchPlaceholder="Search models…"
          aria-label="Model sub-agents may use"
        />
        <Input
          fieldClass="min-w-48 flex-1"
          value={note()}
          maxlength={CHOOSABLE_NOTE_MAX}
          placeholder="What it is for, e.g. fast local file sweeps"
          aria-label="Note for the new model"
          onInput={(e) => setNote(e.currentTarget.value)}
        />
        <Button leading="plus" disabled={!picked()} onClick={() => void add()}>
          Add
        </Button>
      </Row>
    </>
  );
}

function ChoosableRow(props: {
  entry: ChoosableModel;
  onSaveNote: (note: string) => Promise<boolean>;
  onRemove: () => void;
}): JSX.Element {
  const draft = createDraft(() => props.entry.note);
  useUnsavedGuard(draft.dirty);
  const endpointName = (): string =>
    (endpointsListing() ?? []).find((e) => e.id === props.entry.endpointId)
      ?.name ?? "missing";

  const saveNote = async (): Promise<void> => {
    if (draft.dirty() && (await props.onSaveNote(draft.value().trim())))
      toast.success("Note saved.");
  };

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        void saveNote();
      }}
    >
      <Row gap={2} align="center" class="flex-wrap">
        <Text variant="caption" tone={props.entry.available ? "bright" : "dim"}>
          {endpointName()} / {props.entry.model}
        </Text>
        <Chip>{props.entry.local ? "Local" : "Hosted"}</Chip>
        <Show when={!props.entry.available}>
          <Text variant="micro" tone="alert">
            unavailable
          </Text>
        </Show>
        <Input
          fieldClass="min-w-48 flex-1"
          value={draft.value()}
          maxlength={CHOOSABLE_NOTE_MAX}
          placeholder="What it is for"
          aria-label={`Note for ${props.entry.model}`}
          onInput={(e) => draft.set(e.currentTarget.value)}
        />
        <Button type="submit" size="sm" disabled={!draft.dirty()}>
          Save
        </Button>
        <Button
          variant="ghost"
          leading="trash"
          aria-label={`Remove ${props.entry.model}`}
          onClick={props.onRemove}
        />
      </Row>
    </form>
  );
}
