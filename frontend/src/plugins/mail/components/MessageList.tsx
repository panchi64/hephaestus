import { createUniqueId, For, Show, type Accessor } from "solid-js";
import type { JSX } from "@solidjs/web";
import { EmptyState, Resource, Row, Tag, TagList, Text } from "~/ui";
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
        <For each={messages()} keyed={(message) => message.id}>
          {(message, index) => (
            <MessageRow
              message={message()}
              striped={index() % 2 === 1}
              selected={message().id === props.selectedId}
              onOpen={() => props.onOpen(message())}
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
  const loud = () => (props.message.read ? quiet() : "bright");
  const contentId = createUniqueId();
  return (
    <div class={["relative transition-colors", ground()]}>
      {/* Under the content rather than around it, since a button can't hold the labels'
          own button. */}
      <button
        type="button"
        aria-labelledby={contentId}
        aria-current={props.selected ? "true" : undefined}
        class="absolute inset-0"
        onClick={() => props.onOpen()}
      />
      <div
        id={contentId}
        class="pointer-events-none relative flex flex-col gap-0.5 py-3 pr-3 pl-7"
      >
        <Show when={!props.message.read}>
          <span
            aria-hidden="true"
            class="absolute top-4 left-3 size-2 bg-bright"
          />
          <span class="sr-only">Unread</span>
        </Show>
        <Row justify="between" gap={2}>
          <Text variant="name" tone={loud()} truncate>
            {props.message.fromName}
          </Text>
          <Row gap={1} class="shrink-0">
            <Show when={props.message.urgency === "high"}>
              <Tag status="alert">Urgent</Tag>
            </Show>
            <Show when={props.message.spam}>
              <Tag status="warn">Spam</Tag>
            </Show>
            <Text variant="micro" tone={quiet()} class="ml-1">
              {relativeTime(props.message.receivedAt)}
            </Text>
          </Row>
        </Row>
        <Text variant="body" tone={loud()} truncate>
          {props.message.subject}
        </Text>
        <div class="flex items-center gap-2">
          <Text
            variant="caption"
            tone={quiet()}
            truncate
            class="min-w-0 flex-1"
          >
            {props.message.snippet}
          </Text>
          <Show when={props.message.tags.length > 0}>
            <TagList tags={props.message.tags} selected={props.selected} />
          </Show>
        </div>
      </div>
    </div>
  );
}
