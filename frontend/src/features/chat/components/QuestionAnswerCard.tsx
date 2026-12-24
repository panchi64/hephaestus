import { For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { ActionFrame, Stack, Text } from "~/ui";
import type { AnsweredQuestion } from "../model";

/** Padded so ten or more rows keep one gutter width. */
const ordinal = (index: number): string => String(index + 1).padStart(2, "0");

/** The settled ask, rendered where the agent's call is: a user bubble would credit the operator
 *  with a message they never typed. Question wording comes from the backend, warm and cold. */
export function QuestionAnswerCard(props: {
  answers: AnsweredQuestion[];
}): JSX.Element {
  return (
    // The dock's ask frame without the live square (design §10.18).
    <ActionFrame
      tone="question"
      live={false}
      title="Asked you"
      aside={<span class="tabular-nums">{props.answers.length} answered</span>}
    >
      <div class="divide-y divide-line">
        <For each={props.answers}>
          {(answer, index) => (
            <div class="flex gap-3 px-3 py-2">
              <Text
                variant="micro"
                tone="dim"
                class="w-4 shrink-0 pt-1 tabular-nums"
              >
                {ordinal(index())}
              </Text>
              <Stack gap={1} class="min-w-0 flex-1">
                <Text variant="name" tone="dim" class="break-words">
                  {answer.question}
                </Text>
                {/* With no choice the written answer takes its place: the options never
                    limited the reply. */}
                <Show
                  when={answer.selections.length > 0}
                  fallback={
                    <Show when={answer.text}>
                      <Text
                        variant="reading"
                        tone="bright"
                        class="whitespace-pre-wrap break-words"
                      >
                        {answer.text}
                      </Text>
                    </Show>
                  }
                >
                  <Text variant="reading" tone="bright" class="break-words">
                    {answer.selections.join(" · ")}
                  </Text>
                  <Show when={answer.text}>
                    <Text
                      variant="body"
                      tone="default"
                      class="whitespace-pre-wrap break-words"
                    >
                      {answer.text}
                    </Text>
                  </Show>
                </Show>
              </Stack>
            </div>
          )}
        </For>
      </div>
    </ActionFrame>
  );
}
