import { For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { createDraft } from "~/lib/createDraft";
import { Button, Chip, Input, Row, SettingRow } from "~/ui";

const SNOWFLAKE = /^\d+$/;

/** An editable list of Discord ids, saved as each one is added or removed. */
export function IdListField(props: {
  label: string;
  description: string;
  ids: string[];
  /** Resolves whether it saved, so a failed add keeps what was typed. */
  onAdd: (id: string) => Promise<boolean>;
  onRemove: (id: string) => void;
}): JSX.Element {
  const draft = createDraft(() => "");
  const value = () => draft.value().trim();
  const valid = () => SNOWFLAKE.test(value()) && !props.ids.includes(value());

  const add = async () => {
    if (!valid()) return;
    const sent = draft.value();
    if (await props.onAdd(sent.trim())) draft.keep("", sent);
  };

  return (
    <SettingRow
      label={props.label}
      description={props.description}
      below={
        <Show when={props.ids.length}>
          <Row gap={2} wrap class="mt-2">
            <For each={props.ids}>
              {(id) => (
                <Chip
                  leading="close"
                  title="Remove"
                  onClick={() => props.onRemove(id)}
                >
                  {id}
                </Chip>
              )}
            </For>
          </Row>
        </Show>
      }
    >
      <Input
        fieldClass="w-48"
        aria-label={`Add to ${props.label}`}
        placeholder="Numeric id"
        inputmode="numeric"
        value={draft.value()}
        invalid={value() !== "" && !valid()}
        onInput={(e) => draft.set(e.currentTarget.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter") void add();
        }}
      />
      <Button leading="plus" disabled={!valid()} onClick={() => void add()}>
        Add
      </Button>
    </SettingRow>
  );
}
