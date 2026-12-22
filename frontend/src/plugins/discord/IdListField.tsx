import { createSignal, For } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, Chip, Input, Row, Stack, Text } from "~/ui";

const SNOWFLAKE = /^\d+$/;

/** An editable list of Discord ids, saved as each one is added or removed. */
export function IdListField(props: {
  label: string;
  hint: string;
  ids: string[];
  /** Resolves whether it saved, so a failed add keeps what was typed. */
  onAdd: (id: string) => Promise<boolean>;
  onRemove: (id: string) => void;
}): JSX.Element {
  const [draft, setDraft] = createSignal("");
  const value = () => draft().trim();
  const valid = () => SNOWFLAKE.test(value()) && !props.ids.includes(value());

  const add = async () => {
    if (!valid()) return;
    const sent = value();
    if (await props.onAdd(sent)) {
      setDraft((now) => (now.trim() === sent ? "" : now));
    }
  };

  return (
    <Stack gap={2}>
      <Stack gap={1}>
        <Text variant="label" tone="default">
          {props.label}
        </Text>
        <Text variant="caption" tone="dim">
          {props.hint}
        </Text>
      </Stack>
      <Row gap={2} wrap>
        <For
          each={props.ids}
          fallback={
            <Text variant="caption" tone="dim">
              None yet.
            </Text>
          }
        >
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
      <Row gap={2} align="center">
        <Input
          aria-label={`Add to ${props.label}`}
          placeholder="Numeric id"
          inputmode="numeric"
          value={draft()}
          invalid={value() !== "" && !valid()}
          onInput={(e) => setDraft(e.currentTarget.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") void add();
          }}
        />
        <Button
          size="sm"
          leading="plus"
          disabled={!valid()}
          onClick={() => void add()}
        >
          Add
        </Button>
      </Row>
    </Stack>
  );
}
