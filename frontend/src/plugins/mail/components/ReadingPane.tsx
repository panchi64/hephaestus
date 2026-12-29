import { For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  EmptyState,
  Panel,
  Resource,
  Row,
  Stack,
  StatusFlag,
  Text,
} from "~/ui";
import { relativeTime } from "~/lib/format";
import { replyTo, type ComposeStart } from "../compose";
import { refreshMail, useEmailMessage, useReplySuggestions } from "../data";
import type { EmailMessage } from "../model";
import { shownSummary } from "../summary";
import { MessageLabels } from "./MessageLabels";

const URGENCY = {
  low: { status: "idle", label: "Low" },
  normal: { status: "idle", label: "Normal" },
  high: { status: "alert", label: "High" },
} as const;

export interface ReadingPaneProps {
  messageId: string | null;
  onReply: (start: ComposeStart) => void;
}

export function ReadingPane(props: ReadingPaneProps): JSX.Element {
  return (
    <Show
      when={props.messageId}
      keyed
      fallback={
        <div class="flex flex-1 items-center justify-center">
          <EmptyState
            icon="mail"
            message="No message selected"
            hint="Select a message from the list."
          />
        </div>
      }
    >
      {(id) => <OpenMessage id={id} onReply={props.onReply} />}
    </Show>
  );
}

function OpenMessage(props: {
  id: string;
  onReply: (start: ComposeStart) => void;
}): JSX.Element {
  // The listing carries no body, so opening a message fetches it.
  const message = useEmailMessage(() => props.id);
  return (
    <Resource
      data={message}
      errorMessage="Couldn't load this message"
      onRetry={refreshMail}
    >
      {(loaded) => (
        <Show
          when={loaded()}
          fallback={
            <EmptyState
              icon="mail"
              message="This email is no longer here"
              hint="It was moved or deleted, or lost the label it was listed under."
            />
          }
        >
          {(msg) => (
            <Stack gap={4}>
              <MessagePanel message={msg()} onReply={props.onReply} />
              <SuggestedReplies message={msg()} onReply={props.onReply} />
            </Stack>
          )}
        </Show>
      )}
    </Resource>
  );
}

function MessagePanel(props: {
  message: EmailMessage;
  onReply: (start: ComposeStart) => void;
}): JSX.Element {
  return (
    <Panel
      label="Message"
      meta={
        <StatusFlag status={URGENCY[props.message.urgency].status}>
          {URGENCY[props.message.urgency].label}
        </StatusFlag>
      }
    >
      <Stack gap={3}>
        <div class="pb-3">
          <Text variant="readout" tone="bright" as="p" class="break-words">
            {props.message.subject}
          </Text>
          <Row gap={2} align="center" wrap class="mt-1">
            <Text variant="micro" tone="dim">
              From
            </Text>
            <Text variant="name" tone="default">
              {props.message.fromName}
            </Text>
            <Text variant="micro" tone="dim" class="min-w-0 break-all">
              {props.message.from}
            </Text>
            <Text variant="micro" tone="dim" class="ml-auto">
              {relativeTime(props.message.receivedAt)}
            </Text>
          </Row>
          <MessageLabels message={props.message} />
        </div>
        {/* Named, so a model's words are never taken for the sender's. */}
        <Show when={shownSummary(props.message)}>
          {(summary) => (
            <div class="bg-sunken px-3 py-2">
              <Text variant="plate" tone="dim" as="p">
                AI summary
              </Text>
              <Text
                variant="body"
                tone="default"
                as="p"
                class="mt-1 break-words"
              >
                {summary()}
              </Text>
            </div>
          )}
        </Show>
        <Text
          variant="body"
          tone="default"
          as="p"
          class="whitespace-pre-wrap break-words"
        >
          {props.message.body}
        </Text>
        <div>
          <Button
            variant="default"
            size="sm"
            leading="edit"
            onClick={() => props.onReply(replyTo(props.message))}
          >
            Reply
          </Button>
        </div>
      </Stack>
    </Panel>
  );
}

function SuggestedReplies(props: {
  message: EmailMessage;
  onReply: (start: ComposeStart) => void;
}): JSX.Element {
  const suggestions = useReplySuggestions(() => props.message.id);
  return (
    <Resource
      data={suggestions}
      errorMessage="Couldn't load suggested replies"
      onRetry={refreshMail}
      loading={<></>}
      isEmpty={(list) => list.length === 0}
      empty={<></>}
    >
      {(list) => (
        <Panel label="Suggested replies">
          <Row gap={2} wrap>
            <For each={list()}>
              {(suggestion) => (
                <Button
                  variant="default"
                  size="sm"
                  onClick={() =>
                    props.onReply(replyTo(props.message, suggestion.body))
                  }
                >
                  {suggestion.label}
                </Button>
              )}
            </For>
          </Row>
        </Panel>
      )}
    </Resource>
  );
}
