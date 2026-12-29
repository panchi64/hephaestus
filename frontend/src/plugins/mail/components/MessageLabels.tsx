import { createSignal, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  errorText,
  Input,
  ListRow,
  Popover,
  Row,
  Tag,
  Text,
  toast,
} from "~/ui";
import { createInFlight } from "~/lib/inFlight";
import { createSettled } from "~/lib/settled";
import { changeLabels, createLabel, useEmailLabels } from "../data";
import { canCreate, matchingLabels } from "../labels";
import type { EmailMessage, LabelChange } from "../model";

const CREATING = "create";

/** The labels on an open email, and the list to change them from. */
export function MessageLabels(props: { message: EmailMessage }): JSX.Element {
  const settled = createSettled(useEmailLabels(() => props.message.accountId));
  /** By label id, or `CREATING`. */
  const changing = createInFlight();
  const [typed, setTyped] = createSignal("");

  const all = () => settled.value()?.labels ?? [];
  const manageable = () => {
    const found = settled.value();
    return found !== undefined && found.supported && !found.blocked;
  };
  const has = (id: string) => props.message.labels.some((l) => l.id === id);

  const change = (labelId: string, change: LabelChange): void => {
    const { id } = props.message;
    changing
      .run(labelId, () => changeLabels(id, change))
      .catch((err: unknown) =>
        toast.error(`Couldn't change the labels: ${errorText(err)}`),
      );
  };

  const create = (): void => {
    const { id, accountId } = props.message;
    const name = typed().trim();
    changing
      .run(CREATING, async () => {
        const made = await createLabel(accountId, name);
        setTyped("");
        await changeLabels(id, { add: [made.id] });
      })
      .catch((err: unknown) =>
        toast.error(`Couldn't add "${name}": ${errorText(err)}`),
      );
  };

  return (
    <Show when={manageable() || props.message.labels.length > 0}>
      <Row gap={1} align="center" wrap class="mt-2">
        <For each={props.message.labels} keyed={(label) => label.id}>
          {(label) => (
            <Tag
              removing={changing.has(label().id)}
              onRemove={
                manageable()
                  ? () => change(label().id, { remove: [label().id] })
                  : undefined
              }
            >
              {label().name}
            </Tag>
          )}
        </For>
        <Show when={manageable()}>
          <Popover
            panelClass="flex max-h-80 w-64 flex-col"
            onOpen={() => setTyped("")}
            trigger={({ open, setOpen }) => (
              <Button
                variant="ghost"
                size="sm"
                leading="plus"
                aria-haspopup="dialog"
                aria-expanded={open() ? "true" : "false"}
                onClick={() => setOpen(true)}
              >
                Add label
              </Button>
            )}
            panel={() => (
              <>
                <div class="shrink-0 p-2">
                  <Input
                    leading="search"
                    aria-label="Find or create a label"
                    placeholder="Find or create"
                    autocomplete="off"
                    ref={(el) => queueMicrotask(() => el.focus())}
                    value={typed()}
                    onInput={(e) => setTyped(e.currentTarget.value)}
                    onKeyDown={(e) => {
                      if (e.key !== "Enter" || !canCreate(all(), typed()))
                        return;
                      e.preventDefault();
                      create();
                    }}
                  />
                </div>
                <div class="scrollbar-thin min-h-0 overflow-y-auto pb-1">
                  <For
                    each={matchingLabels(all(), typed())}
                    keyed={(label) => label.id}
                    fallback={
                      <Show when={typed().trim() === ""}>
                        <Text
                          variant="caption"
                          tone="dim"
                          as="p"
                          class="px-3 pb-2"
                        >
                          No labels yet. Type a name to create one.
                        </Text>
                      </Show>
                    }
                  >
                    {(label) => (
                      <ListRow
                        label={label().name}
                        content
                        selectable
                        selected={has(label().id)}
                        onClick={() => {
                          const { id } = label();
                          change(
                            id,
                            has(id) ? { remove: [id] } : { add: [id] },
                          );
                        }}
                      />
                    )}
                  </For>
                  <Show when={canCreate(all(), typed())}>
                    <div class="px-2 pt-1">
                      <Button
                        variant="ghost"
                        size="sm"
                        leading="plus"
                        class="max-w-full"
                        pending={changing.has(CREATING)}
                        onClick={create}
                      >
                        <span class="truncate">{`Create "${typed().trim()}"`}</span>
                      </Button>
                    </div>
                  </Show>
                </div>
              </>
            )}
          />
        </Show>
      </Row>
    </Show>
  );
}
