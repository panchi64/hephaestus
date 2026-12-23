import { createMemo, createSignal, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  confirmThen,
  Divider,
  EmptyState,
  errorText,
  Modal,
  Resource,
  Row,
  Stack,
  Text,
} from "~/ui";
import { num, plural } from "~/lib/format";
import { auditDuplicates, deleteMemory } from "../data";
import { remainingGroups, type DuplicateCheck, type Memory } from "../model";

/** Near-duplicate memories, resolved by deleting the extras. Mounted only while open. */
export function DuplicatesDialog(props: { onClose: () => void }): JSX.Element {
  const check = createMemo((): Promise<DuplicateCheck> => auditDuplicates());
  const [deleted, setDeleted] = createSignal<ReadonlySet<string>>(new Set());

  const remove = (memory: Memory) =>
    confirmThen({
      title: "Delete memory?",
      detail: `"${memory.description}" can't be recovered.`,
      confirmLabel: "Delete",
      tone: "alert",
      run: async () => {
        await deleteMemory(memory.id);
        setDeleted((ids) => new Set([...ids, memory.id]));
      },
      success: "Memory deleted",
      failure: (err) => `Couldn't delete the memory: ${errorText(err)}`,
    });

  return (
    <Modal
      open
      onClose={props.onClose}
      dirty={false}
      title="Duplicate memories"
      class="max-w-2xl"
      footer={
        <Button variant="ghost" onClick={props.onClose}>
          Close
        </Button>
      }
    >
      <Resource
        data={check}
        loadingLabel="Looking for duplicates"
        errorMessage="Couldn't check for duplicates."
      >
        {(result) => {
          const groups = () => remainingGroups(result().groups, deleted());
          return (
            <Stack gap={4}>
              <Show when={result().unchecked}>
                <Text variant="caption" tone="warn">
                  {plural(result().unchecked, "memory", "memories")} without an
                  embedding couldn't be compared.
                </Text>
              </Show>
              <Show
                when={groups().length}
                fallback={
                  <EmptyState
                    icon="check"
                    message="No duplicates found"
                    hint="The compared memories appear distinct."
                  />
                }
              >
                <Text variant="body" tone="dim">
                  {plural(groups().length, "near-duplicate group")} found.
                  Delete the extra ones.
                </Text>
                <For each={groups()}>
                  {(group) => (
                    <div class="overflow-hidden border border-line bg-surface">
                      <div class="flex items-center justify-between bg-raised px-4 py-2">
                        <Text variant="label" tone="dim">
                          Similarity
                        </Text>
                        <Text variant="readout" tone="warn">
                          {num(group.similarity * 100, 0)}%
                        </Text>
                      </div>
                      <Stack gap={2} class="p-4">
                        <For each={group.memories}>
                          {(m, i) => (
                            <>
                              <Show when={i() > 0}>
                                <Divider />
                              </Show>
                              <Row justify="between" align="start" gap={3}>
                                <Text
                                  variant="body"
                                  class="min-w-0 break-words"
                                >
                                  {m.content}
                                </Text>
                                <Button
                                  variant="danger"
                                  size="sm"
                                  leading="trash"
                                  onClick={() => void remove(m)}
                                >
                                  Delete
                                </Button>
                              </Row>
                            </>
                          )}
                        </For>
                      </Stack>
                    </div>
                  )}
                </For>
              </Show>
            </Stack>
          );
        }}
      </Resource>
    </Modal>
  );
}
