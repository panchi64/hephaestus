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
          {(message) => (
            <MessageRow
              message={message}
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
  selected: boolean;
  onOpen: () => void;
}): JSX.Element {
  return (
    <button
      type="button"
      aria-current={props.selected ? "true" : undefined}
      class={[
        "flex w-full flex-col gap-0.5 px-3 py-2 text-left transition-colors hover:bg-raised",
        { "bg-raised": props.selected },
      ]}
      onClick={() => props.onOpen()}
    >
      <Row justify="between" align="start" gap={2}>
        <Text
          variant="name"
          tone={props.message.read ? "dim" : "bright"}
          truncate
        >
          {props.message.fromName}
        </Text>
        <Text variant="micro" tone="dim" class="shrink-0">
          {relativeTime(props.message.receivedAt)}
        </Text>
      </Row>
      <Text
        variant="body"
        tone={props.message.read ? "dim" : "default"}
        truncate
      >
        {props.message.subject}
      </Text>
      <Text variant="caption" tone="dim" truncate>
        {props.message.snippet}
      </Text>
      <Row gap={1} wrap>
        <Show when={props.message.urgency === "high"}>
          <StatusFlag status="alert">Urgent</StatusFlag>
        </Show>
        <Show when={props.message.spam}>
          <StatusFlag status="warn">Spam</StatusFlag>
        </Show>
        <For each={props.message.tags.slice(0, 2)}>
          {(tag) => <StatusFlag status="idle">{tag}</StatusFlag>}
        </For>
      </Row>
    </button>
  );
}
