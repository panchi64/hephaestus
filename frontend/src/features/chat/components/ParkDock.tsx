import { createMemo, createSignal, Show, untrack } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  ActionButtons,
  ActionFrame,
  Composer,
  Text,
  type ActionButtonSpec,
} from "~/ui";
import { isOneClickPark } from "../approvalDecisions";
import {
  PLAN_SUBMIT_TOOL,
  type Park,
  type ParkDraft,
} from "../stream/approvals";
import type { InboxState } from "../inbox";
import type { ApprovalDecision, QuestionAnswer, QuestionReply } from "../model";
import {
  allPagesAnswered,
  answersFor,
  pageAnswered,
  parkPages,
} from "../parkPages";
import { ApprovalPanel } from "./ApprovalPanel";
import { InboxDock, type InboxActions } from "./InboxDock";
import { QuestionPanel } from "./QuestionPanel";

/**
 * Where a parked run asks: in the composer's slot, or above it for a sub-agent's (`who`).
 * The park submits as one body; input lives in `ParkDraft` since a re-derive remounts this.
 * Stop is always offered because a question has no "deny".
 * The frost silently breaks with an opaque layer behind, an ancestor `opacity < 1`, or a
 * `bg-*` inside.
 */
export function ParkDock(props: {
  park: Park;
  draft: ParkDraft;
  onDraft: (next: Partial<ParkDraft>) => void;
  /** Resolves whether it was accepted; a failure has already been reported. */
  onSubmit: (settlement: {
    decisions?: ApprovalDecision[];
    answers?: QuestionAnswer[];
  }) => Promise<boolean>;
  onStop: () => void;
  /** Listed here: the dock holds its usual slot, and it lands on the same resume. */
  inbox?: InboxState;
  inboxActions?: InboxActions;
  /** What the submitted plan is called, once its record is read. */
  planTitle?: string;
  /** Unset where there is no viewport (a compare pane), or the plan is on screen. */
  onReadPlan?: () => void;
  /** The sub-agent asking, when it isn't the thread's own. */
  who?: string;
  /** On to another ask waiting beside this one. */
  next?: ActionButtonSpec;
}): JSX.Element {
  const pages = createMemo(() => parkPages(props.park));
  /** Clamped: a park can lose a call while the dock is up, leaving the index past the end. */
  const index = () =>
    Math.min(props.draft.page, Math.max(pages().length - 1, 0));
  const page = () => pages()[index()];
  const asking = () => {
    const at = page();
    return at?.kind === "question" ? at : undefined;
  };
  const isLast = () => index() >= pages().length - 1;
  const submitting = (): boolean => props.park.answering;

  const setReply = (callId: string, at: number, reply: QuestionReply) => {
    const current = props.draft.replies[callId] ?? [];
    const next = [...current];
    next[at] = reply;
    props.onDraft({
      replies: { ...props.draft.replies, [callId]: next },
    });
  };

  /** Derived from the decisions, so the card's buttons stay the one owner of the verdict. */
  const revising = createMemo(() =>
    props.draft.decisions.some((d) => !d.approved && d.intent === "revise"),
  );

  const ready = createMemo(() =>
    allPagesAnswered(pages(), props.draft.replies, props.draft.allDecided),
  );
  const canAdvance = () =>
    page() !== undefined &&
    pageAnswered(page(), props.draft.replies, props.draft.allDecided);

  /** One call and nothing else: Approve and Deny submit on the click. */
  const oneClick = () =>
    isOneClickPark(props.park.approvals.length, props.park.questions.length);

  const label = () =>
    props.park.questions.length > 0 && props.park.approvals.length > 0
      ? "Answer and decide"
      : props.park.questions.length > 0
        ? "Send answer"
        : "Submit decision";

  /** The composer replaces the disabled submit button, so it must carry the same refusal
   *  or `submit` would drop the note silently. */
  const sendBlocked = (): string | null =>
    ready()
      ? null
      : "Everything asked here is sent together. Answer the rest first.";

  /** `note` rides on every call the operator asked to revise. */
  async function submit(
    note?: string,
    settled?: ApprovalDecision[],
  ): Promise<boolean> {
    if ((!settled && !ready()) || submitting()) return false;
    return props.onSubmit({
      decisions:
        props.park.approvals.length > 0
          ? (settled ?? props.draft.decisions).map((d) =>
              !d.approved && d.intent === "revise" && note
                ? { ...d, message: note }
                : d,
            )
          : [],
      answers: answersFor(props.park, props.draft.replies),
    });
  }

  const title = (): string => (props.who ? `${props.who} · ${ask()}` : ask());
  const ask = (): string => {
    if (props.park.stale) return "Answered elsewhere";
    if (page()?.kind === "question")
      return props.who ? "Question" : "Question · waiting for your answer";
    const approvals = props.park.approvals;
    if (approvals.length === 1)
      return approvals[0].name === PLAN_SUBMIT_TOOL
        ? "Plan · approve to build"
        : `Approval needed · ${approvals[0].name}`;
    return `Approval needed · ${approvals.length} actions`;
  };

  const secondary = (): ActionButtonSpec[] => [
    // The operator's only interrupt while the dock holds the composer's slot.
    { label: props.who ? "Stop sub-agent" : "Stop", onClick: props.onStop },
    ...(props.next ? [props.next] : []),
    ...(index() > 0
      ? [{ label: "Back", onClick: () => props.onDraft({ page: index() - 1 }) }]
      : []),
  ];

  return (
    <div class="heph-glass flex flex-col">
      <ActionFrame
        tone={asking() ? "question" : "approval"}
        title={title()}
        live={!props.park.stale}
        aside={
          pages().length > 1 && !props.park.stale
            ? `${index() + 1} / ${pages().length}`
            : undefined
        }
      >
        <Show
          when={!props.park.stale}
          fallback={
            <Text as="p" variant="body" tone="dim" class="px-3 py-3">
              This was answered in another window. This thread will catch up
              shortly.
            </Text>
          }
        >
          {/* Listed first: queued messages are context for the answer. */}
          <Show when={props.inbox?.items.length ? props.inbox : undefined}>
            {(inbox) => <InboxDock inbox={inbox()} {...props.inboxActions} />}
          </Show>

          <Show when={asking()}>
            {(at) => (
              <QuestionPanel
                question={at().question}
                reply={props.draft.replies[at().callId]?.[at().index]}
                onChange={(reply) => setReply(at().callId, at().index, reply)}
                secondary={secondary()}
                submitLabel={
                  isLast() ? (submitting() ? "Sending…" : undefined) : "Next"
                }
                submitDisabled={
                  isLast() ? !ready() || submitting() : !canAdvance()
                }
                onSubmit={() =>
                  isLast()
                    ? void submit()
                    : props.onDraft({ page: index() + 1 })
                }
              />
            )}
          </Show>

          {/* Hidden rather than unmounted off its page, so an open call stays open. */}
          <Show when={props.park.approvals.length > 0}>
            <div class={{ hidden: page()?.kind !== "approvals" }}>
              <ApprovalPanel
                approvals={props.park.approvals}
                given={props.draft.decisions}
                planTitle={props.planTitle}
                answering={submitting()}
                named={props.park.approvals.length === 1}
                /* The keys work from anywhere on the page, and sub-agents' asks replace
                   each other unprompted: a press meant for one would settle the next. */
                keys={oneClick() && !props.who}
                onSettle={
                  oneClick() ? (given) => submit(undefined, given) : undefined
                }
                onReadPlan={props.onReadPlan}
                onChange={(given, decided) =>
                  props.onDraft({ decisions: given, allDecided: decided })
                }
              />
            </div>
          </Show>

          {/* Only a revision needs words now, as it resumes the same turn. */}
          <Show when={revising() && isLast()}>
            <div class="border-t border-line px-3 py-3">
              <RevisionNote
                note={props.draft.note}
                onNote={(note) => props.onDraft({ note })}
                sending={submitting()}
                sendBlocked={sendBlocked()}
                onSend={(text) => submit(text)}
              />
            </div>
          </Show>

          {/* While revising, the composer's SEND submits; a second button would post an
              empty request. */}
          <Show when={!asking()}>
            <div class="flex justify-end border-t border-line">
              <ActionButtons
                buttons={[
                  ...secondary(),
                  ...(revising() || oneClick()
                    ? []
                    : [
                        {
                          label: submitting() ? "Sending…" : label(),
                          primary: true,
                          disabled: !ready() || submitting(),
                          onClick: () => void submit(),
                        },
                      ]),
                ]}
              />
            </div>
          </Show>
        </Show>
      </ActionFrame>
    </div>
  );
}

/** What should change about the plan. The dock's draft holds the words, since this unmounts
 *  with every page and every move of the dock. No `storageKey`: they are not a draft of the
 *  next message. */
function RevisionNote(props: {
  note: string;
  onNote: (note: string) => void;
  sending: boolean;
  sendBlocked: string | null;
  onSend: (text: string) => Promise<boolean>;
}): JSX.Element {
  const [held, setHeld] = createSignal<string | null>(
    untrack(() => props.note) || null,
  );
  return (
    <Composer
      bare
      autofocus
      sendLabel="Revise"
      placeholder="What should change about this plan?"
      sendBlocked={props.sendBlocked}
      prefill={held()}
      onPrefillConsumed={() => setHeld(null)}
      onText={(note) => {
        // Empty until the held words are in the field, and again once they are sent, when
        // the draft keeps them in case the send fails.
        if (held() === null && (note || !props.sending)) props.onNote(note);
      }}
      onSend={props.onSend}
    />
  );
}
