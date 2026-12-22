import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, Row, StatusFlag, Text } from "~/ui";
import { AllowHostContext, type AllowHost } from "../allowHostContext";
import { allowDomain } from "../data/egress";
import type { Subagent, SubagentStatus } from "../data";
import { createStickToBottom } from "../stickToBottom";
import { SubagentApproval } from "./SubagentApproval";
import { SubagentDesignation } from "./SubagentDesignation";
import { SubagentTranscript } from "./SubagentTranscript";

/** The same reading as the card's, in the flag's vocabulary. `blocked` is the only one
 *  that is a request rather than a report, so it is the only one that warns. */
const FLAG: Record<SubagentStatus, "nominal" | "warn" | "alert" | "idle"> = {
  running: "nominal",
  queued: "idle",
  blocked: "warn",
  done: "nominal",
  failed: "alert",
  cancelled: "idle",
  stopped: "idle",
};

const LABEL: Record<SubagentStatus, string> = {
  running: "Working",
  queued: "Queued",
  blocked: "Waiting for you",
  done: "Done",
  failed: "Failed",
  cancelled: "Stopped",
  stopped: "Stopped early",
};

/**
 * One sub-agent, filling the panel: its brief, its approval if it is stuck on one, and
 * its transcript.
 *
 * It takes the whole pane instead of unfolding under its card: a live transcript grows
 * as it streams and would slide the next row out from under the cursor.
 */
export function SubagentDetail(props: {
  subagent: Subagent;
  /** Back to the list of sub-agents. */
  onBack: () => void;
  /** Re-read the cards — after a decision the operator just gave this one. */
  onSettled?: () => void;
}): JSX.Element {
  const follow = createStickToBottom();
  const allowHost: AllowHost = async (host) => {
    await allowDomain(props.subagent.conversationId, host);
  };
  return (
    <div class="flex h-full min-h-0 flex-col gap-2">
      <div class="flex shrink-0 flex-col gap-1">
        <Row gap={2} align="center" wrap>
          <Button
            variant="ghost"
            size="sm"
            leading="chevron-left"
            onClick={() => props.onBack()}
          >
            All agents
          </Button>
          <StatusFlag status={FLAG[props.subagent.status]} dot>
            {LABEL[props.subagent.status]}
          </StatusFlag>
        </Row>
        <Row gap={2} align="center" wrap>
          <SubagentDesignation subagent={props.subagent} />
          <Text variant="label" tone="bright">
            {props.subagent.handle}
          </Text>
        </Row>
        {/* The brief in full, the first thing to read when a sub-agent answered the wrong
            question. Capped, so a long brief can't push the transcript out of the pane. */}
        <div class="scrollbar-thin max-h-20 overflow-y-auto">
          <Text variant="micro" tone="dim" class="block break-words">
            {props.subagent.name} · {props.subagent.task}
          </Text>
        </div>
      </div>

      {/* Keyed by run: the panel's requests and picks belong to one run, so another
          run gets a new panel and never the previous one's cards. */}
      <Show
        when={props.subagent.status === "blocked" && props.subagent.runId}
        keyed
      >
        {(runId) => (
          <div class="shrink-0">
            <SubagentApproval
              runId={runId}
              subagent={props.subagent}
              onSettled={() => props.onSettled?.()}
            />
          </div>
        )}
      </Show>

      <div class="relative flex min-h-0 flex-1 flex-col">
        <div
          ref={follow.ref}
          onScroll={follow.onScroll}
          class="scrollbar-thin min-h-0 min-w-0 flex-1 overflow-y-auto"
        >
          <div ref={follow.contentRef}>
            {/* Its commands run in its own thread, so an allowed host applies to that thread. */}
            <AllowHostContext value={allowHost}>
              <SubagentTranscript subagent={props.subagent} />
            </AllowHostContext>
          </div>
        </div>
        <Show when={!follow.pinned()}>
          <Button
            variant="default"
            size="sm"
            leading="chevron-down"
            onClick={follow.jump}
            class="absolute bottom-2 left-1/2 -translate-x-1/2 bg-surface"
          >
            Jump to latest
          </Button>
        </Show>
      </div>
    </div>
  );
}
