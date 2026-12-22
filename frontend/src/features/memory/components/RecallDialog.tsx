import { createSignal, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  EmptyState,
  errorText,
  Input,
  Modal,
  Row,
  Stack,
  StatusFlag,
  Text,
  toast,
} from "~/ui";
import { num } from "~/lib/format";
import { recall } from "../data";
import type { RecallHit } from "../model";

/** Try what recall returns for a query. Mounted only while open. */
export function RecallDialog(props: { onClose: () => void }): JSX.Element {
  const [query, setQuery] = createSignal("");
  const [hits, setHits] = createSignal<RecallHit[] | null>(null);
  const [recalling, setRecalling] = createSignal(false);

  const run = async () => {
    const q = query().trim();
    if (!q || recalling()) return;
    setRecalling(true);
    try {
      setHits(await recall(q, 8));
    } catch (err) {
      toast.error(`Couldn't recall: ${errorText(err)}`);
    } finally {
      setRecalling(false);
    }
  };

  return (
    <Modal
      open
      onClose={props.onClose}
      // A search box holds no work to lose.
      dirty={false}
      onSubmit={() => void run()}
      title="Recall"
      class="max-w-2xl"
    >
      <Stack gap={4}>
        <Row gap={2} align="end">
          <div class="min-w-0 flex-1">
            <Input
              label="Query"
              value={query()}
              onInput={(e) => setQuery(e.currentTarget.value)}
              placeholder="What should Talos recall?"
            />
          </div>
          <Button
            variant="primary"
            disabled={!query().trim() || recalling()}
            onClick={() => void run()}
          >
            {recalling() ? "Recalling…" : "Recall"}
          </Button>
        </Row>
        <Show when={hits()}>
          {(found) => (
            <Show
              when={found().length}
              fallback={
                <EmptyState
                  icon="search"
                  message="No hits"
                  hint="Nothing recalled for that query."
                />
              }
            >
              <Stack gap={2}>
                <For each={found()}>
                  {(hit) => (
                    <div class="border border-line bg-surface p-3">
                      <Row justify="between" align="center">
                        <StatusFlag status="info">{hit.matchedBy}</StatusFlag>
                        <Text variant="micro" tone="dim">
                          Score {num(hit.score, 3)}
                        </Text>
                      </Row>
                      <Text variant="body" class="mt-2 break-words">
                        {hit.content}
                      </Text>
                    </div>
                  )}
                </For>
              </Stack>
            </Show>
          )}
        </Show>
      </Stack>
    </Modal>
  );
}
