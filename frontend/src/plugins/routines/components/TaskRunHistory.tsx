import { createSignal, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  ExpandableText,
  Icon,
  Modal,
  Resource,
  Row,
  Stack,
  StatusFlag,
  Text,
} from "~/ui";
import { dateTime, relativeTime } from "~/lib/format";
import { routineRunState, runStateSpec } from "~/lib/runState";
import { openThread } from "~/features/chat/data";
import { refreshTaskRuns, useTaskRuns } from "../data";
import type { TaskRun, TaskRunOutcome } from "../model";

const OUTCOME_ICON: Record<
  TaskRunOutcome,
  "check" | "warning" | "lock" | "close" | "clock"
> = {
  ok: "check",
  error: "warning",
  blocked: "lock",
  cancelled: "close",
  skipped: "clock",
};

const spec = (run: TaskRun) => runStateSpec(routineRunState(run.outcome));

const SUMMARY_LIMIT = 120;
const RUNS_PAGE = 6;

/** An expanded routine's runs, newest first, each with a way into its thread. */
export function TaskRunHistory(props: { taskId: string }): JSX.Element {
  const runs = useTaskRuns(() => props.taskId);
  const [limit, setLimit] = createSignal(RUNS_PAGE);
  const [outputRun, setOutputRun] = createSignal<TaskRun | null>(null);

  return (
    <Stack gap={2}>
      <Text variant="label" tone="dim">
        Run history
      </Text>
      <Resource
        data={runs}
        onRetry={refreshTaskRuns}
        errorMessage="Couldn't load the run history"
        isEmpty={(list) => list.length === 0}
        empty={
          <Text variant="body" tone="dim">
            No runs yet.
          </Text>
        }
      >
        {(list) => (
          <Stack gap={0}>
            <For each={list().slice(0, limit())} keyed={(run) => run.id}>
              {(run) => (
                <div class="flex flex-col gap-1 py-2">
                  <Row gap={2} align="center">
                    <Icon
                      name={
                        run().outcome === null
                          ? "activity"
                          : OUTCOME_ICON[run().outcome!]
                      }
                      size={12}
                      class="shrink-0 text-dim"
                    />
                    <span class="flex-1" />
                    <StatusFlag status={spec(run()).status}>
                      {spec(run()).word}
                    </StatusFlag>
                    <Text variant="micro" tone="dim">
                      {relativeTime(run().startedAt)}
                    </Text>
                    <Show when={run().conversationId}>
                      {(id) => (
                        <Button
                          variant="ghost"
                          size="sm"
                          leading="chat"
                          onClick={() => openThread(id())}
                        >
                          Open thread
                        </Button>
                      )}
                    </Show>
                  </Row>
                  <Show
                    when={run().summary}
                    fallback={
                      <Text variant="micro" tone="dim">
                        No summary
                      </Text>
                    }
                  >
                    {(summary) => (
                      <>
                        <ExpandableText
                          text={summary()}
                          limit={SUMMARY_LIMIT}
                          variant="micro"
                          tone="dim"
                        />
                        <Show when={summary().length > SUMMARY_LIMIT}>
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => setOutputRun(run())}
                            class="self-start"
                          >
                            View output
                          </Button>
                        </Show>
                      </>
                    )}
                  </Show>
                </div>
              )}
            </For>
            <Show when={list().length > limit()}>
              <Button
                variant="ghost"
                size="sm"
                leading="chevron-down"
                onClick={() => setLimit((n) => n + RUNS_PAGE)}
                class="mt-1 self-start"
              >
                Show more ({list().length - limit()})
              </Button>
            </Show>
          </Stack>
        )}
      </Resource>

      <Modal
        open={outputRun() !== null}
        onClose={() => setOutputRun(null)}
        dirty={false}
        title="Run output"
        class="max-w-2xl"
        footer={
          <Button variant="ghost" onClick={() => setOutputRun(null)}>
            Close
          </Button>
        }
      >
        <Show when={outputRun()}>
          {(run) => (
            <Stack gap={3}>
              <Row gap={2} align="center">
                <StatusFlag status={spec(run()).status}>
                  {spec(run()).word}
                </StatusFlag>
                <Text variant="micro" tone="dim">
                  {dateTime(run().startedAt)}
                </Text>
              </Row>
              <div
                class="overflow-auto bg-raised p-3 font-mono"
                style={{ "max-height": "60vh" }}
              >
                <Text variant="body" tone="dim" class="whitespace-pre-wrap">
                  {run().summary ?? "No summary"}
                </Text>
              </div>
            </Stack>
          )}
        </Show>
      </Modal>
    </Stack>
  );
}
