import { For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { useAmbientField } from "~/lib/stores/ambient";
import { ErrorState, Text } from "~/ui";
import type { Command } from "../commands/model";

/** How many commands the plate offers; the rest are a `/` away in the composer. */
const COMMAND_LIMIT = 4;

export interface NewThreadPlateProps {
  /** Who the first message goes to. */
  speaker: string;
  /** The folder the thread will work in, when one is staged. */
  project?: string;
  model: string;
  /** The permission level's label. */
  level: string;
  private: boolean;
  /** Facts that could not be read, which would otherwise read as none being set. */
  unread?: { message: string; reason?: string; onRetry: () => void };
  commands: readonly Command[];
  /** Put a command in the composer. */
  onCommand: (name: string) => void;
}

function Fact(props: { label: string; children: JSX.Element }): JSX.Element {
  return (
    <div class="grid grid-cols-[5rem_minmax(0,1fr)] items-baseline gap-3 border-b border-line py-1.5">
      <Text variant="label" tone="dim">
        {props.label}
      </Text>
      <Text variant="body" tone="default" class="truncate">
        {props.children}
      </Text>
    </div>
  );
}

/** What a thread with nothing said yet shows: what the first message will run with,
 *  and a few commands to start from. Everything here is also a control in the
 *  composer below; this says the values out loud before the first send. */
export function NewThreadPlate(props: NewThreadPlateProps): JSX.Element {
  useAmbientField();
  const offered = () =>
    props.commands.filter((c) => !c.shadowedBy).slice(0, COMMAND_LIMIT);
  return (
    <div class="flex max-w-xl flex-col px-4 py-3">
      <Text variant="meta" tone="dim">
        New thread
      </Text>
      <Text variant="body" tone="bright" as="h2" class="mt-1 font-medium">
        Message {props.speaker}
      </Text>
      <Show
        when={props.unread}
        fallback={
          <div class="mt-3 border-t border-line">
            <Fact label="Project">{props.project ?? "No project"}</Fact>
            <Show when={props.model}>
              <Fact label="Model">{props.model}</Fact>
            </Show>
            <Fact label="Level">{props.level}</Fact>
            <Show when={props.private}>
              <Fact label="Private">Kept in the PIN-locked area</Fact>
            </Show>
          </div>
        }
      >
        {(unread) => (
          <ErrorState
            message={unread().message}
            hint={unread().reason}
            onRetry={unread().onRetry}
          />
        )}
      </Show>
      <Show when={offered().length > 0}>
        <Text variant="plate" tone="dim" class="mt-4 mb-1">
          Commands
        </Text>
        <For each={offered()}>
          {(command) => (
            <button
              type="button"
              class="grid grid-cols-[minmax(5rem,max-content)_minmax(0,1fr)] items-baseline gap-3 py-1.5 text-left hover:bg-raised"
              onClick={() => props.onCommand(command.name)}
            >
              <Text variant="code" tone="bright">
                /{command.name}
              </Text>
              <Text variant="caption" tone="dim" class="truncate">
                {command.description}
              </Text>
            </button>
          )}
        </For>
      </Show>
    </div>
  );
}
