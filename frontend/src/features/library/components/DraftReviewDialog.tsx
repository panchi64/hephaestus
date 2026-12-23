import { For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, Modal, Stack, StatusFlag, Text } from "~/ui";
import type { DraftReview } from "../review";

/** What a draft would become, risky fields first, and the Publish that binds it. */
export function DraftReviewDialog(props: {
  noun: string;
  review: DraftReview | null;
  publishing: boolean;
  onPublish: (review: DraftReview) => void;
  onClose: () => void;
}): JSX.Element {
  return (
    <Modal
      open={props.review !== null}
      dirty={false}
      onClose={props.onClose}
      title={`Review ${props.noun} "${props.review?.name ?? ""}"`}
      class="max-w-2xl"
    >
      <Show when={props.review}>
        {(review) => (
          <Stack gap={3}>
            <dl class="grid grid-cols-[minmax(8rem,auto)_1fr] gap-x-4 gap-y-2">
              <For each={review().fields}>
                {(field) => (
                  <>
                    <dt class="flex items-start gap-2">
                      <Text
                        variant="label"
                        tone={field.risky ? "bright" : "dim"}
                      >
                        {field.label}
                      </Text>
                      <Show when={field.risky}>
                        <StatusFlag status="warn">CHECK</StatusFlag>
                      </Show>
                    </dt>
                    <dd class="min-w-0">
                      <Text variant="body" class="break-words">
                        {typeof field.value === "string"
                          ? field.value
                          : field.value.join(", ")}
                      </Text>
                    </dd>
                  </>
                )}
              </For>
            </dl>
            <Show when={review().files.length > 0}>
              <Text variant="label" tone="dim">
                Files: {review().files.join(", ")}
              </Text>
            </Show>
            <Show when={review().body.trim()}>
              <Text
                as="pre"
                variant="code"
                class="scrollbar-thin max-h-72 overflow-auto bg-bg p-3 whitespace-pre-wrap"
              >
                {review().body}
              </Text>
            </Show>
            <div class="flex justify-end gap-2">
              <Button variant="ghost" onClick={props.onClose}>
                Cancel
              </Button>
              <Button
                variant="primary"
                disabled={props.publishing}
                onClick={() => props.onPublish(review())}
              >
                {props.publishing ? "Publishing…" : "Publish"}
              </Button>
            </div>
          </Stack>
        )}
      </Show>
    </Modal>
  );
}
