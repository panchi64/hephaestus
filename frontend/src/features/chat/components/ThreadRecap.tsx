import { Show, createMemo } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, ExpandableText, Icon, Panel, StatusDot, Text } from "~/ui";
import { relativeTime } from "~/lib/format";
import { useNow } from "~/lib/useNow";
import type { ChatSummary } from "../model";
import { runState, showThreadRecap } from "../recapVisibility";
import { runStateSpec } from "../runState";

/** About two lines of the reading register before MORE. */
const RECAP_PREVIEW_CHARS = 280;

/** One legend over one value — the whole vocabulary of the footer. */
function Cell(props: {
  label: string;
  value: JSX.Element;
  /** A state mark before the value, for the one cell that carries a state. */
  mark?: JSX.Element;
}): JSX.Element {
  return (
    <div class="flex min-w-0 flex-col gap-0.5">
      <Text variant="plate" tone="dim">
        {props.label}
      </Text>
      <span class="flex min-w-0 items-center gap-1.5">
        {props.mark}
        <Text variant="meta" tone="default" class="min-w-0 truncate">
          {props.value}
        </Text>
      </span>
    </div>
  );
}

/** The backend writes the summary once a thread has idled. The last outcome is shown beside it
 *  because a summary written before a failure won't say so. */
export function ThreadRecap(props: {
  /** The thread, as the shared session list already knows it. */
  summary: () => ChatSummary | undefined;
  /** True while a run is driving this thread — a recap is for a thread at rest. */
  streaming: () => boolean;
  /** Put it away for this visit. */
  onDismiss: () => void;
}): JSX.Element {
  const state = createMemo(() => {
    const s = props.summary();
    return s ? runState(s) : undefined;
  });

  const now = useNow(60_000);
  const cold = createMemo(() =>
    showThreadRecap(props.summary(), {
      streaming: props.streaming(),
      now: now(),
    }),
  );

  return (
    <Show when={cold() && props.summary()}>
      {(s) => (
        <Panel
          label="Thread recap"
          class="mb-3"
          meta={
            <Button
              variant="ghost"
              size="sm"
              aria-label="Dismiss thread recap"
              onClick={() => props.onDismiss()}
            >
              <Icon name="close" size={14} />
            </Button>
          }
        >
          <ExpandableText
            text={s().workSummary ?? ""}
            limit={RECAP_PREVIEW_CHARS}
            variant="reading"
            tone="default"
            class="block"
          />
          <div class="mt-3 flex flex-wrap items-start gap-x-6 gap-y-1">
            <Cell
              label="Opened"
              value={relativeTime(s().createdAt, new Date(now()))}
            />
            {/* The run registry is bounded, so a finished thread can carry no outcome. */}
            <Show when={state()}>
              {(st) => (
                <Cell
                  label="Last run"
                  value={runStateSpec(st(), s().awaitingKind).readout}
                  mark={
                    <StatusDot
                      status={runStateSpec(st(), s().awaitingKind).status}
                    />
                  }
                />
              )}
            </Show>
          </div>
        </Panel>
      )}
    </Show>
  );
}
