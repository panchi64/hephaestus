import { createMemo, createSignal, Show } from "solid-js";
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
 * Where a parked run asks. For the thread's own run it takes the composer's slot, since a
 * parked run can't act on a message; a sub-agent's ask (`who`) sits above it.
 *
 * - Everything the park holds submits together: the run resumes once, on one body. Its
 *   questions are paged one at a time, with the approvals as the last page.
 * - What is typed lives on the controller (`ParkDraft`), because a park can re-derive and
 *   remount this with answers half written.
 * - Stop is always offered: a question has no "deny" to leave through.
 *
 * The frost is lost, silently, if anything opaque paints between this and the transcript,
 * if any ancestor has `opacity < 1`, or if anything inside adds a `bg-*` of its own.
 */
export function ParkDock(props: {
  park: Park;
  /** What has been entered so far, and how to change it — held by the controller. */
  draft: ParkDraft;
  onDraft: (next: Partial<ParkDraft>) => void;
  onSubmit: (settlement: {
    decisions?: ApprovalDecision[];
    answers?: QuestionAnswer[];
  }) => void | Promise<void>;
  onStop: () => void;
  /** What is waiting in the inbox when the run parks. Listed here because the dock holds
   *  the slot it would otherwise be managed from, and because it lands on the same
   *  resume as the answer — a park is the one moment both are in flight at once. */
  inbox?: InboxState;
  inboxActions?: InboxActions;
  /** Put the Plan panel on screen, for a park holding a submitted plan. Left unset by
   *  hosts that have no viewport — a compare pane — where the card simply does not offer
   *  the button. */
  onReadPlan?: () => void;
  /** The sub-agent asking, when it isn't the thread's own. */
  who?: string;
  /** On to another ask waiting beside this one. */
  next?: ActionButtonSpec;
}): JSX.Element {
  const pages = createMemo(() => parkPages(props.park));
  /** Clamped on read: a park can gain or lose a call while the dock is up (a stale
   *  reconciliation, a replay), and a remembered index past the end would render
   *  nothing at all rather than the last question. */
  const index = () =>
    Math.min(props.draft.page, Math.max(pages().length - 1, 0));
  const page = () => pages()[index()];
  const asking = () => {
    const at = page();
    return at?.kind === "question" ? at : undefined;
  };
  const isLast = () => index() >= pages().length - 1;
  const [submitting, setSubmitting] = createSignal(false);

  const setReply = (callId: string, at: number, reply: QuestionReply) => {
    const current = props.draft.replies[callId] ?? [];
    const next = [...current];
    next[at] = reply;
    props.onDraft({
      replies: { ...props.draft.replies, [callId]: next },
    });
  };

  /** Whether the operator has asked for changes rather than given a verdict.
   *
   *  Derived from the decisions rather than tracked beside them, and that is also what
   *  makes the composer need no Cancel of its own: the card's three buttons stay on
   *  screen above it, so changing one's mind back to Approve is the same click it always
   *  was and puts the ordinary submit button back. A Cancel here would be a second owner
   *  of an answer the card already holds, and the two would disagree the moment either
   *  moved. */
  const revising = createMemo(() =>
    props.draft.decisions.some((d) => !d.approved && d.intent === "revise"),
  );

  const ready = createMemo(() =>
    allPagesAnswered(pages(), props.draft.replies, props.draft.allDecided),
  );
  const canAdvance = () =>
    page() !== undefined &&
    pageAnswered(page(), props.draft.replies, props.draft.allDecided);

  /** A single call with nothing else to answer: a verdict is the whole decision, so
   *  APPROVE and DENY submit on the click and the submit button is not shown. */
  const oneClick = () =>
    isOneClickPark(props.park.approvals.length, props.park.questions.length);

  const label = () =>
    props.park.questions.length > 0 && props.park.approvals.length > 0
      ? "Answer and decide"
      : props.park.questions.length > 0
        ? "Send answer"
        : "Submit decision";

  /** Why the composer's SEND cannot settle this park yet, or null when it can.
   *
   *  The composer replaces the submit button while a revision is being written, so
   *  without this it would also replace the button's *disabled* state — and a park that
   *  held anything besides the plan would take the operator's note, refuse it in
   *  `submit`'s `ready()` guard, and say nothing about why. `sendBlocked` is the
   *  composer's own answer to "what you have is fine, but it would be refused": the
   *  field stays live, so the note being typed survives while the operator goes and
   *  answers the rest.
   *
   *  Unreachable today — plan mode withholds everything else that could defer, so a park
   *  carrying a plan carries nothing else. Written anyway, because the dead end it would
   *  leave has only Stop in it, and the cost of the guard is one string. */
  const sendBlocked = (): string | null =>
    ready()
      ? null
      : "This request settles in one go — answer the rest of it first.";

  /** Settle the whole park in one body. `note` is what the operator wrote in the
   *  composer, and it rides on every call they asked for changes to — the one kind of no
   *  that is a request rather than a refusal. */
  async function submit(
    note?: string,
    settled?: ApprovalDecision[],
  ): Promise<void> {
    if ((!settled && !ready()) || submitting()) return;
    setSubmitting(true);
    try {
      await props.onSubmit({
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
    } finally {
      setSubmitting(false);
    }
  }

  /** The band's legend: what kind of ask this page is, in a few words. */
  const title = (): string => (props.who ? `${props.who} · ${ask()}` : ask());
  const ask = (): string => {
    if (props.park.stale) return "Answered elsewhere";
    if (page()?.kind === "question")
      return props.who ? "Question" : "Question · agent is waiting";
    const approvals = props.park.approvals;
    if (approvals.length === 1)
      return approvals[0].name === PLAN_SUBMIT_TOOL
        ? "Plan · approve to build"
        : `Approval needed · ${approvals[0].name}`;
    return `Approval needed · ${approvals.length} actions`;
  };

  /** The dock's own cells, sharing whichever footer the page has: the way out, and
   *  the way back a page. */
  const secondary = (): ActionButtonSpec[] => [
    // The way out. See the note above — this is the operator's only interrupt
    // while the dock holds the composer's slot.
    { label: props.who ? "Stop agent" : "Stop", onClick: props.onStop },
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
          // Where the operator is, when there is more than one place to be. A single
          // page says nothing — a position readout over one item is furniture.
          pages().length > 1 && !props.park.stale
            ? `${index() + 1} / ${pages().length}`
            : undefined
        }
      >
        <Show
          when={!props.park.stale}
          fallback={
            <Text as="p" variant="body" tone="dim" class="px-3 py-3">
              This was settled from another session; the transcript will catch
              up shortly.
            </Text>
          }
        >
          {/* What the operator queued before the run stopped to ask. It is listed
              first because it is context for the answer rather than part of it: a
              message written a minute ago may be what the agent is now asking about,
              and it will reach the model on the same resume this answer does. Without
              it the queue is invisible from the one surface the operator is looking at
              — the dock has taken the slot its bubbles are normally managed from. */}
          <Show when={props.inbox?.items.length ? props.inbox : undefined}>
            {(inbox) => <InboxDock inbox={inbox()} {...props.inboxActions} />}
          </Show>

          {/* A question page's footer is the choice list's own: its primary is Next
              until the last page, where it settles the whole park. The page position
              rides the band's aside. */}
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

          {/* **Mounted for the life of the dock, hidden off its page**, where a question
              is mounted only on its own. The asymmetry is not a style choice: a question
              is stateless here (its reply lives in the draft, so remounting it costs
              nothing), while the approval cards hold their own verdicts and grant ticks
              and publish them *on change*. Unmounted on the way to another page, they
              come back blank while the draft still says decided — cards showing nothing
              chosen above an enabled submit — and the next click would rebuild the batch
              from that empty state, dropping every verdict beside it. */}
          <Show when={props.park.approvals.length > 0}>
            <div class={{ hidden: page()?.kind !== "approvals" }}>
              <ApprovalPanel
                approvals={props.park.approvals}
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

          {/* Asking for changes is the one answer that needs words, so it borrows the
              operator's own input rather than growing a second one inside the card. The
              real `Composer`: ⌘/Ctrl+Enter sends, the field autosizes, and SEND says what this
              particular send does. `bare` because it is sitting inside the dock's own
              surface, and no `storageKey` because a note about this plan is not a draft
              of the next message.

              **Only for a revision, and the asymmetry is the point.** A revision resumes
              the *same* turn straight into another draft — if the operator does not say
              what was wrong now, they never get to. A rejection ends it, and the composer
              they are handed back is the ordinary one, where saying why is just the next
              message. So the card that used to carry a textarea for both answers now
              stops the operator for the one that cannot wait. */}
          <Show when={revising() && isLast()}>
            <div class="border-t border-line px-3 py-3">
              <Composer
                bare
                autofocus
                sendLabel="Revise"
                placeholder="What should change about this plan?"
                sendBlocked={sendBlocked()}
                onSend={(text) => void submit(text)}
              />
            </div>
          </Show>

          {/* The approvals page's footer. While the note is being written, SEND is the
              composer's own — a second submit beside it would be two buttons doing one
              thing, one of which would post an empty request for changes. It carries
              the same refusal the button would have (`sendBlocked`), so hiding the
              button hides no state. The approvals are always the last page, so the
              submit here is always the settling one. */}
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
