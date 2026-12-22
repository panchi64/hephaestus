import { For, Match, Show, Switch, createMemo } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, LoadingText, Text } from "~/ui";
import type { SubagentTranscript as Transcript } from "../subagentTranscript";
import { SubagentReport } from "./SubagentReport";
import { TurnBlocks } from "./TurnBlocks";

/** What a sub-agent did, live, drawn with the main room's own `TurnBlocks`. Without a
 *  turn's actions: rewinding or forking it would cut across the agent it works for. */
export function SubagentTranscript(props: {
  transcript: Transcript;
}): JSX.Element {
  return (
    <div class="flex flex-col gap-2">
      {/* Messages before `loading`: a re-read on a status change must not blank the pane. */}
      <Switch>
        <Match when={props.transcript.failed()}>
          <div class="flex items-center gap-2">
            <Text variant="caption" tone="alert">
              That sub-agent's transcript could not be read.
            </Text>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => props.transcript.retry()}
            >
              Try again
            </Button>
          </div>
        </Match>
        <Match when={props.transcript.messages()}>
          {(messages) => {
            // Iterated by id: a re-read returns fresh messages, and keying by reference
            // would remount every turn.
            const ids = createMemo(() => messages().map((m) => m.id));
            const byId = createMemo(
              () => new Map(messages().map((m) => [m.id, m] as const)),
            );
            return (
              <For each={ids()}>
                {(id) => (
                  <Show when={byId().get(id)}>
                    {(message) => (
                      <Switch
                        fallback={
                          <Text
                            variant="micro"
                            tone="dim"
                            class="min-w-0 break-words whitespace-pre-wrap"
                          >
                            {message().content}
                          </Text>
                        }
                      >
                        <Match when={message().role === "assistant"}>
                          <TurnBlocks
                            blocks={message().blocks}
                            streaming={message().streaming === true}
                          />
                        </Match>
                        {/* The first is the brief; any later one is the operator's. */}
                        <Match
                          when={message().role === "user" && id !== ids()[0]}
                        >
                          <Text
                            variant="body"
                            class="ml-auto block w-fit max-w-[85%] border border-line-strong bg-raised px-3 py-2 break-words whitespace-pre-wrap"
                          >
                            {message().content}
                          </Text>
                        </Match>
                        <Match when={message().role === "subagent"}>
                          <SubagentReport message={message()} />
                        </Match>
                      </Switch>
                    )}
                  </Show>
                )}
              </For>
            );
          }}
        </Match>
        <Match when={props.transcript.loading()}>
          <LoadingText label="Reading the transcript" />
        </Match>
      </Switch>
    </div>
  );
}
