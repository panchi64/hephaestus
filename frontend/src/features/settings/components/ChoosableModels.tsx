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
import { createDraft } from "~/lib/createDraft";
import {
  changeChoosableModels,
  refreshChoosableModels,
  useChoosableModels,
} from "../data";
import {
  CHOOSABLE_NOTE_MAX,
  choosableKey,
  withRestored,
  type ChoosableModel,
} from "../model";

const save = async (
  ...change: Parameters<typeof changeChoosableModels>
): Promise<boolean> => {
  try {
    await changeChoosableModels(...change);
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
  const [adding, setAdding] = createSignal(false);
  useUnsavedGuard(() => note().trim() !== "");

  const add = async (): Promise<void> => {
    const sent = { picked: picked(), note: note() };
    const sel = decodeModelValue(sent.picked);
    if (!sel || adding()) return;
    const entry = {
      endpointId: sel.endpointId,
      model: sel.model,
      note: sent.note.trim(),
    };
    setAdding(true);
    const added = await save((list) => [...list, entry]);
    setAdding(false);
    if (!added) return;
    setPicked((now) => (now === sent.picked ? "" : now));
    setNote((now) => (now === sent.note ? "" : now));
  };

  const remove = async (target: ChoosableModel): Promise<void> => {
    const key = choosableKey(target);
    let at = 0;
    const removed = await save((list) => {
      at = list.findIndex((e) => choosableKey(e) === key);
      return list.filter((e) => choosableKey(e) !== key);
    });
    if (!removed) return;
    toast.success(`Removed ${target.model}.`, {
      action: {
        label: "Undo",
        onClick: () =>
          void save((list) => withRestored(list, target, at, choosableKey)),
        outlivesLock: true,
      },
    });
  };

  const editNote = (target: ChoosableModel, text: string): Promise<boolean> =>
    save((list) =>
      list.map((e) =>
        choosableKey(e) === choosableKey(target) ? { ...e, note: text } : e,
      ),
    );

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
        <Button
          leading="plus"
          disabled={!picked()}
          pending={adding()}
          onClick={() => void add()}
        >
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
    const sent = draft.value();
    if (!draft.dirty() || !(await props.onSaveNote(sent.trim()))) return;
    draft.keep(sent.trim(), sent);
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
