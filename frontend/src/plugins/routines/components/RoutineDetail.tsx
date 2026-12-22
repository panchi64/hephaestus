import { For, Show, createSignal } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  Chip,
  Field,
  Row,
  Stack,
  StatusFlag,
  Text,
  copyToClipboard,
} from "~/ui";
import { dateTime } from "~/lib/format";
import { openThread } from "~/features/chat/data";
import { approveRoutine, rotateRoutineWebhook } from "../actions";
import { cronWords } from "../cronWords";
import type { OutputChannel, ScheduledTask } from "../model";
import { agentLabel, humanizeSchedule, isDraft } from "../schedule";
import { TaskRunHistory } from "./TaskRunHistory";

export const OUTPUT_LABEL: Record<OutputChannel, string> = {
  chat: "Thread",
  notification: "Notification",
};

/** An expanded routine: what it does, when it runs and how its runs ended. */
export function RoutineDetail(props: { task: ScheduledTask }): JSX.Element {
  const [approving, setApproving] = createSignal(false);
  const isAgent = () => props.task.kind === "agent";

  const approve = async () => {
    setApproving(true);
    await approveRoutine(props.task);
    setApproving(false);
  };

  return (
    <div class="bg-raised px-4 py-3">
      <div class="grid grid-cols-1 gap-4 md:grid-cols-2">
        <Stack gap={3}>
          <Show when={isDraft(props.task)}>
            <Row gap={3} align="center" class="flex-wrap">
              <StatusFlag status="warn" dot>
                Draft, waiting for your approval
              </StatusFlag>
              <Button
                variant="primary"
                size="sm"
                leading="check"
                pending={approving()}
                onClick={() => void approve()}
              >
                Approve
              </Button>
            </Row>
          </Show>
          <Field
            label={isAgent() ? "Prompt" : "Reminder text"}
            value={props.task.prompt}
          />
          <Row gap={4} class="flex-wrap">
            <Field
              label="Schedule"
              value={humanizeSchedule(props.task.schedule)}
            />
            <Show
              when={
                props.task.schedule.cron && cronWords(props.task.schedule.cron)
              }
            >
              <Field label="Cron" value={props.task.schedule.cron!} />
            </Show>
            <Show when={isAgent()}>
              <Field label="Agent" value={agentLabel(props.task.agentName)} />
              <Field label="Output" value={OUTPUT_LABEL[props.task.output]} />
            </Show>
          </Row>
          <Show when={props.task.preAuthorized.length > 0}>
            <Stack gap={1}>
              <Text variant="label" tone="dim">
                Pre-authorized
              </Text>
              <Row gap={2} class="flex-wrap">
                <For each={props.task.preAuthorized}>
                  {(scope) => <Chip>{scope}</Chip>}
                </For>
              </Row>
            </Stack>
          </Show>
          <Show when={props.task.upcoming.length > 0}>
            <Stack gap={1}>
              <Text variant="label" tone="dim">
                Upcoming
              </Text>
              <For each={props.task.upcoming}>
                {(at) => (
                  <Text variant="micro" tone="dim" class="font-mono">
                    {dateTime(at)}
                  </Text>
                )}
              </For>
            </Stack>
          </Show>
          <Show when={props.task.lastRunAt}>
            <Field label="Last run" value={dateTime(props.task.lastRunAt!)} />
          </Show>
          <Show when={props.task.conversationId}>
            <div>
              <Button
                variant="ghost"
                size="sm"
                leading="chat"
                onClick={() => openThread(props.task.conversationId!)}
              >
                Open latest thread
              </Button>
            </div>
          </Show>
          <Show when={props.task.schedule.type === "webhook"}>
            <Stack gap={1}>
              <Text variant="label" tone="dim">
                Webhook URL
              </Text>
              <Row gap={2} align="center" class="flex-wrap">
                <Text variant="micro" tone="dim" class="break-all font-mono">
                  {props.task.webhookUrl ?? "—"}
                </Text>
                <Show when={props.task.webhookUrl}>
                  <Button
                    variant="ghost"
                    size="sm"
                    leading="copy"
                    onClick={() =>
                      copyToClipboard(props.task.webhookUrl!, "Webhook URL")
                    }
                  >
                    Copy
                  </Button>
                </Show>
                <Button
                  variant="ghost"
                  size="sm"
                  leading="refresh"
                  onClick={() => void rotateRoutineWebhook(props.task)}
                >
                  Rotate
                </Button>
              </Row>
            </Stack>
          </Show>
        </Stack>

        <TaskRunHistory taskId={props.task.id} />
      </div>
    </div>
  );
}
