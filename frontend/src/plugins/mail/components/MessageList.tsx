import { For, Show, type Accessor } from "solid-js";
import type { JSX } from "@solidjs/web";
import { EmptyState, Resource, Row, StatusFlag, Text } from "~/ui";
import { relativeTime } from "~/lib/format";
import { refreshMail } from "../data";
import type { EmailMessage } from "../model";

export interface MessageListProps {
  messages: Accessor<EmailMessage[]>;
  selectedId: string | null;
  emptyMessage: string;
  emptyHint?: string;
  onOpen: (message: EmailMessage) => void;
}

export function MessageList(props: MessageListProps): JSX.Element {
  return (
    <Resource
      data={props.messages}
      errorMessage="Couldn't load messages"
      onRetry={refreshMail}
      isEmpty={(messages) => messages.length === 0}
      empty={
        <EmptyState
          icon="mail"
          message={props.emptyMessage}
          hint={props.emptyHint}
        />
      }
    >
      {(messages) => (
        <For each={messages()}>
          {(message, index) => (
            <MessageRow
              message={message}
              striped={index() % 2 === 1}
              selected={message.id === props.selectedId}
              onOpen={() => props.onOpen(message)}
            />
          )}
        </For>
      )}
    </Resource>
  );
}

function MessageRow(props: {
  message: EmailMessage;
  /** Every other row, so neighbouring messages read apart. */
  striped: boolean;
  selected: boolean;
  onOpen: () => void;
}): JSX.Element {
  const ground = () => {
    if (props.selected) return "heph-selected-edge bg-selected";
    return `hover:bg-selected/65 ${props.striped ? "bg-stripe" : "bg-bg"}`;
  };
  // Dim text would be too faint on the open row's fill.
  const quiet = () => (props.selected ? "default" : "dim");
  // The accents are only legible on the page's own ground.
  const flagGround = () => (props.selected ? "bg-bg px-1" : undefined);
  const loud = () => (props.message.read ? quiet() : "bright");
  return (
    <button
      type="button"
      aria-current={props.selected ? "true" : undefined}
      class={[
        "relative flex w-full flex-col gap-0.5 py-3 pr-3 pl-7 text-left transition-colors",
        ground(),
      ]}
      onClick={() => props.onOpen()}
    >
      <Show when={!props.message.read}>
        <span
          aria-hidden="true"
          class="absolute top-4 left-3 size-2 bg-bright"
        />
        <span class="sr-only">Unread</span>
      </Show>
      <Row justify="between" align="start" gap={2}>
        <Text variant="name" tone={loud()} truncate>
          {props.message.fromName}
        </Text>
        <Text variant="micro" tone={quiet()} class="shrink-0">
          {relativeTime(props.message.receivedAt)}
        </Text>
      </Row>
      <Text variant="body" tone={loud()} truncate>
        {props.message.subject}
      </Text>
      <Text variant="caption" tone={quiet()} truncate>
        {props.message.snippet}
      </Text>
      <Row gap={1} wrap>
        <Show when={props.message.urgency === "high"}>
          <StatusFlag status="alert" class={flagGround()}>
            Urgent
          </StatusFlag>
        </Show>
        <Show when={props.message.spam}>
          <StatusFlag status="warn" class={flagGround()}>
            Spam
          </StatusFlag>
        </Show>
        <For each={props.message.tags.slice(0, 2)}>
          {(tag) => (
            <Text variant="meta" tone={quiet()} class="py-0.5">
              {tag}
            </Text>
          )}
        </For>
      </Row>
    </button>
  );
}
