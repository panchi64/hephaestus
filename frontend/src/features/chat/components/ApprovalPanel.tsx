import { createSignal, flush, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  ActionButtons,
  Button,
  cx,
  Disclosure,
  Row,
  Stack,
  StatusFlag,
  Text,
} from "~/ui";
import {
  decisionsFor,
  ONE_CLICK_KEYS,
  settlesImmediately,
  type Answer,
} from "../approvalDecisions";
import { useKeymap } from "~/lib/keymap";
import { formatArgs } from "../data";
import type { Approval, ApprovalDecision } from "../model";
import { PLAN_SUBMIT_TOOL } from "../stream/approvals";
import { AutoReason, CautionsAndGrant } from "./ApprovalCautions";
import { createGrantToggle } from "./ConversationGrantToggle";

/** `formatArgs` doesn't truncate, so a whole file would push the buttons off the dock. */
const ARGS_MAX_HEIGHT = "max-h-40";

/**
 * Approve or deny parked calls. Reports upward: `ParkDock` submits one body for the whole
 * park. The conversation grant is off by default and the backend derives its scope. A
 * submitted plan differs only in presentation, keyed off the tool name.
 */
export function ApprovalPanel(props: {
  approvals: Approval[];
  /** A `revise` decision carries no message; the dock attaches the note on send. */
  onChange: (decisions: ApprovalDecision[], allDecided: boolean) => void;
  /** Omit where there is no viewport to hold the Plan panel. */
  onReadPlan?: () => void;
  /** The surrounding frame already names the single call. */
  named?: boolean;
  /** For a lone call: a verdict settles at once. Not called for a request for changes. */
  onSettle?: (decisions: ApprovalDecision[]) => void | Promise<void>;
  /** Bind Y / N. Off where a second panel may be on screen; one key can't answer two. */
  keys?: boolean;
}): JSX.Element {
  const [answers, setAnswers] = createSignal<Record<string, Answer>>({});
  const grant = createGrantToggle();

  const isPlan = (approval: Approval) => approval.name === PLAN_SUBMIT_TOOL;

  const decisionsOf = (given: Record<string, Answer>) =>
    decisionsFor(props.approvals, given, (a, approved) =>
      grant.scope(a.name, approved),
    );

  const emit = (given: Record<string, Answer>) => {
    props.onChange(
      decisionsOf(given),
      props.approvals.every((a) => a.toolCallId in given),
    );
  };

  let settled = false;
  const decide = (
    toolCallId: string,
    approved: boolean,
    intent: "deny" | "revise" = "deny",
  ) => {
    if (settled) return;
    const answer: Answer = { approved, intent };
    const next = { ...answers(), [toolCallId]: answer };
    setAnswers(next);
    emit(next);
    if (props.onSettle && settlesImmediately(answer)) {
      settled = true;
      // Released when the submission ends so a failed delivery can be answered again.
      void Promise.resolve(props.onSettle(decisionsOf(next))).finally(() => {
        settled = false;
      });
    }
  };

  // Unmodified keys, which the keymap ignores while a field has focus.
  useKeymap(() => {
    const only = props.approvals[0];
    if (!props.keys || !props.onSettle || props.approvals.length !== 1 || !only)
      return [];
    return [
      {
        combo: ONE_CLICK_KEYS.approve,
        run: () => decide(only.toolCallId, true),
      },
      {
        combo: ONE_CLICK_KEYS.deny,
        run: () => decide(only.toolCallId, false, "deny"),
      },
    ];
  });

  const planTitle = (approval: Approval): string =>
    typeof approval.args.title === "string" ? approval.args.title : "Untitled";
  const planSteps = (approval: Approval): number =>
    Array.isArray(approval.args.steps) ? approval.args.steps.length : 0;

  return (
    <div class="flex flex-col divide-y divide-line">
      <For each={props.approvals}>
        {(approval) => {
          const answer = () => answers()[approval.toolCallId];
          const verdict = () => {
            const given = answer();
            if (!given) return null;
            if (given.approved) return { tone: "nominal", label: "Approved" };
            return given.intent === "revise"
              ? { tone: "warn", label: "Changes requested" }
              : { tone: "alert", label: "Denied" };
          };
          return (
            <Stack gap={3} class="px-3 py-3">
              <Show when={!props.named || verdict()}>
                <Row gap={2} align="center" class="flex-wrap">
                  <Show when={!props.named}>
                    <Text
                      variant="meta"
                      tone="bright"
                      class="min-w-0 break-all"
                    >
                      {approval.name}
                    </Text>
                  </Show>
                  <Show when={verdict()} keyed>
                    {(v) => (
                      <StatusFlag
                        status={v.tone as "nominal" | "alert" | "warn"}
                      >
                        {v.label}
                      </StatusFlag>
                    )}
                  </Show>
                </Row>
              </Show>

              <Show
                when={isPlan(approval)}
                fallback={
                  /* Most tools have no `explanation`; the summary is safe to show because
                     `summarize_call` elides at the source. */
                  <Show when={approval.explanation || approval.summary}>
                    {(line) => (
                      <Text variant="body" tone="bright">
                        {line()}
                      </Text>
                    )}
                  </Show>
                }
              >
                <Text variant="body" tone="bright">
                  {planTitle(approval)}
                </Text>
                <Row gap={2} align="center">
                  <Text variant="meta" tone="dim">
                    {planSteps(approval) === 1
                      ? "1 step"
                      : `${planSteps(approval)} steps`}
                  </Text>
                  <Show when={props.onReadPlan}>
                    <Button
                      variant="ghost"
                      size="sm"
                      leading="route"
                      onClick={() => props.onReadPlan?.()}
                    >
                      Read the plan
                    </Button>
                  </Show>
                </Row>
              </Show>

              <AutoReason reason={approval.autoReason} />

              {/* Not `approval.summary`, which is elided: show the call as made. */}
              <Show when={Object.keys(approval.args).length > 0}>
                <Disclosure label="Show call">
                  <div
                    class={cx(
                      "overflow-y-auto border border-line bg-bg px-3 py-2",
                      ARGS_MAX_HEIGHT,
                    )}
                  >
                    <Text
                      as="div"
                      variant="code"
                      tone="bright"
                      class="whitespace-pre-wrap break-words"
                    >
                      {formatArgs(approval.args)}
                    </Text>
                  </div>
                </Disclosure>
              </Show>

              {/* A plan is answered once, so there is nothing to grant. */}
              <CautionsAndGrant
                cautions={approval}
                grantable={!isPlan(approval)}
                checked={grant.isAllowed(approval.name)}
                onChange={(v) => {
                  grant.set(approval.name, v);
                  flush();
                  emit(answers());
                }}
              />

              {/* The filled cell is the verdict given, Approve until then. */}
              <ActionButtons
                buttons={[
                  {
                    label: "Approve",
                    kbd: props.keys && props.onSettle ? "Y" : undefined,
                    primary: !answer() || answer()!.approved,
                    onClick: () => decide(approval.toolCallId, true),
                  },
                  ...(isPlan(approval)
                    ? [
                        {
                          label: "Request changes",
                          primary:
                            answer()?.approved === false &&
                            answer()?.intent === "revise",
                          onClick: () =>
                            decide(approval.toolCallId, false, "revise"),
                        },
                      ]
                    : []),
                  {
                    label: isPlan(approval) ? "Reject" : "Deny",
                    kbd: props.keys && props.onSettle ? "N" : undefined,
                    primary:
                      answer()?.approved === false &&
                      answer()?.intent === "deny",
                    onClick: () => decide(approval.toolCallId, false, "deny"),
                  },
                ]}
              />
            </Stack>
          );
        }}
      </For>
    </div>
  );
}
