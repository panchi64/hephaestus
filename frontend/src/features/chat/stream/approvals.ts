/**
 * Settling the calls a run parked on — the permissions it needs and the questions it
 * asked.
 *
 * A parked run resumes only when one body covers *every* call it stopped for, approvals and
 * questions alike, so each surface posts its whole set at once. The open stream carries the
 * results back.
 *
 * A 409 means the run was already decided elsewhere, and resubmitting would 409 forever: the
 * cards turn *stale* (visible, inert, explained) and the thread is read again. Any other
 * failure leaves them interactive.
 *
 * Whether anything is parked is read off the blocks, never tracked beside them.
 */

import { createMemo, createSignal, type Accessor } from "solid-js";
import { api, isApiError } from "~/lib/api";
import { toast, type ActionTone } from "~/ui";
import { roomThread, threadToast } from "../whileShown";
import { couldnt } from "../couldnt";
import { awaitingKindOf } from "./awaitingKind";
import { liveRunIdOf } from "./liveRun";
import { bumpGrantsRevision } from "../data/conversations";
import type { ApprovalOutcomeDTO } from "../data/wire";
import { isAnswered } from "../model";
import type {
  Approval,
  ApprovalDecision,
  ChatMessage,
  QuestionAnswer,
  QuestionBlock,
  QuestionReply,
} from "../model";
import { settleDecision, type PatchById } from "./patch";

export interface ApprovalDeps {
  messages: ChatMessage[];
  patchById: PatchById;
  /** Whether a turn is in flight — a park is by definition the live turn waiting. */
  sending: () => boolean;
  /** The run the room is currently attached to. What decides whether a parked call is
   *  *this* turn's — see `park` for why the streaming flag could not. */
  activeRunId: () => string | null;
  /** Reconcile with whatever the winning decision did, after this one lost the race. */
  reconcileStaleDecision: () => Promise<void>;
}

/** The tool whose approval is a submitted plan. */
export const PLAN_SUBMIT_TOOL = "plan_submit";

/** What the live turn is parked on, for the dock that takes over the composer. `null`
 *  when nothing is — which is what puts the composer back. */
export interface Park {
  /** The message the park belongs to; every submit is addressed to its run. */
  messageId: string;
  approvals: Approval[];
  /** The submitted plan in this park, when it holds one. It is in `approvals` too, and the
   *  dock decides it there with everything else; this marks it as a document, which can be
   *  sent back for changes and gets no standing grant. */
  planApproval: Approval | null;
  questions: QuestionBlock["question"][];
  /** True once a submitted decision for this park 409'd. The dock stays up, inert and
   *  explained, until the refetch reconciles — putting the composer back on a 409 would
   *  suggest the run had moved on, which is exactly what nobody yet knows. */
  stale: boolean;
}

/** What the operator has said to the park so far, before they submit it. Held by the controller:
 *  the dock remounts whenever the park drops for a moment, as when the run is steered. */
export interface ParkDraft {
  /** One per parked approval, as the cards have collected them. */
  decisions: ApprovalDecision[];
  /** Whether every approval in the park has a verdict — the cards' own answer, which
   *  they know and a count here would only approximate. */
  allDecided: boolean;
  /** Replies per parked `ask_user` call, positional within the call. */
  replies: Record<string, QuestionReply[]>;
  /** Which page of the dock the operator is on. */
  page: number;
}

const emptyDraft = (): ParkDraft => ({
  decisions: [],
  allDecided: false,
  replies: {},
  page: 0,
});

export interface ApprovalOps {
  /** The kind of the room's live, unanswered park, or null. */
  awaitingKind: Accessor<ActionTone | null>;
  /** What the operator has entered into the dock but not yet submitted. */
  parkDraft: Accessor<ParkDraft>;
  patchParkDraft: (next: Partial<ParkDraft>) => void;
  /** Throw away what was entered — on a stop, and once a park has settled. */
  clearParkDraft: () => void;
  /** What the live turn is parked on, or `null`. The dock renders this. */
  park: Accessor<Park | null>;
  /** Settle everything a park is waiting on — decisions and answers in one call,
   *  because the run resumes on one body covering all of it. The dock clears once
   *  submitted. Resolves whether it was accepted; a failure has been reported. */
  resolvePark: (
    messageId: string,
    settlement: {
      decisions?: ApprovalDecision[];
      answers?: QuestionAnswer[];
    },
  ) => Promise<boolean>;
  /** Decide a message's host-command approvals. Approved commands begin running
   *  and denied ones close out optimistically; the stream confirms the outcome. */
  resolveHostCommands: (
    messageId: string,
    decisions: ApprovalDecision[],
  ) => Promise<void>;
}

/**
 * Whether a message is the live turn's, told by its run and not by whether it streams:
 * `message.injected` splits a parked turn into two messages, and the parked calls stay on the
 * first, which has stopped streaming. With no run id yet, before the first event lands, one
 * still streaming or detached counts.
 */
const inLiveRun =
  (runId: string | null) =>
  (m: ChatMessage): boolean =>
    m.runId !== undefined
      ? m.runId === runId
      : Boolean(m.streaming || m.detached);

const parkedIn =
  (runId: string | null) =>
  (m: ChatMessage): boolean =>
    inLiveRun(runId)(m) &&
    Boolean(
      m.blocks?.some((b) => b.kind === "approval" || b.kind === "question"),
    );

/** The calls a park waits on, which stay the same across the remounts a draft outlives. */
const parkKey = (p: Park | null): string | null =>
  p
    ? [
        ...p.approvals.map((a) => a.toolCallId),
        ...p.questions.map((q) => q.toolCallId),
      ].join(" ")
    : null;

const NO_DRAFT: ParkDraft = emptyDraft();

export function createApprovalOps(deps: ApprovalDeps): ApprovalOps {
  // `key` is the park the draft was collected for. A park settled anywhere but this dock
  // (another tab, a channel) never clears the draft, and the cards only publish on
  // change, so a draft read against the next park would offer its submit with the last
  // one's verdicts. One signal, so two patches in one frame each see the other.
  const [held, setHeld] = createSignal<{
    key: string | null;
    draft: ParkDraft;
  }>({ key: null, draft: emptyDraft() });
  const patchParkDraft = (next: Partial<ParkDraft>): void => {
    const key = parkKey(park());
    setHeld((current) =>
      current.key === key
        ? { key, draft: { ...current.draft, ...next } }
        : { key, draft: { ...emptyDraft(), ...next } },
    );
  };
  const clearParkDraft = (): void => {
    setHeld({ key: null, draft: emptyDraft() });
  };

  // Gated on `sending()`, so it clears once the run is no longer in flight. A detached turn
  // still counts as sending: its run may be parked on the backend.
  const park = createMemo<Park | null>(() => {
    if (!deps.sending()) return null;
    const live = deps.messages.findLast(
      parkedIn(liveRunIdOf(deps.messages, deps.activeRunId())),
    );
    if (!live) return null;
    const approvals: Approval[] = [];
    const questions: QuestionBlock["question"][] = [];
    for (const b of live.blocks ?? []) {
      if (b.kind === "approval") approvals.push(b.approval);
      else if (b.kind === "question" && !isAnswered(b.question))
        questions.push(b.question);
    }
    if (!approvals.length && !questions.length) return null;
    const plan = approvals.find((a) => a.name === PLAN_SUBMIT_TOOL) ?? null;
    return {
      messageId: live.id,
      approvals,
      planApproval: plan,
      questions,
      stale: approvals.some((a) => a.stale) || questions.some((q) => q.stale),
    };
  });

  // A host command waits as a terminal of its own and not as a park, but the run waits too.
  const awaitingKind = createMemo(() => {
    const p = park();
    if (p || !deps.sending()) return awaitingKindOf(p, false);
    const runId = liveRunIdOf(deps.messages, deps.activeRunId());
    return awaitingKindOf(
      null,
      deps.messages.some(
        (m) =>
          inLiveRun(runId)(m) &&
          (m.blocks?.some(
            (b) => b.kind === "host_command" && b.command.phase === "pending",
          ) ??
            false),
      ),
    );
  });

  /** POST everything a message's parked run is waiting on, then apply an optimistic patch.
   *  Resolves whether it was accepted. */
  async function submitDecisions(
    messageId: string,
    body: { decisions?: ApprovalDecision[]; answers?: QuestionAnswer[] },
    optimistic: (m: ChatMessage) => void,
  ): Promise<boolean> {
    const msg = deps.messages.find((m) => m.id === messageId);
    if (!msg?.runId) return false;
    const decisions = body.decisions ?? [];
    const say = threadToast(roomThread());
    try {
      const outcome = await api.post<ApprovalOutcomeDTO>(
        `/runs/${msg.runId}/approve`,
        { decisions, answers: body.answers ?? [] },
      );
      deps.patchById(messageId, optimistic);
      // A recorded conversation grant must show on the strip now, not on the next
      // stream toggle — nudge the grants resource to refetch.
      if (outcome?.granted?.length) bumpGrantsRevision();
      return true;
    } catch (err) {
      if (isApiError(err) && err.status === 409) {
        deps.patchById(messageId, (m) => {
          for (const b of m.blocks ?? []) {
            if (b.kind === "approval") b.approval.stale = true;
            else if (b.kind === "question") b.question.stale = true;
            else if (b.kind === "host_command" && b.command.phase === "pending")
              b.command.phase = "stale";
          }
        });
        say.error(err.detail);
        // The thread the decision was for is no longer the one on screen.
        if (!deps.messages.some((m) => m.id === messageId)) return false;
        deps.reconcileStaleDecision().catch(() => {
          toast.error(
            "Couldn't reload this thread. Open another and come back to refresh it.",
          );
        });
        return false;
      }
      say.error(
        couldnt(body.answers?.length ? "send the answer" : "send that", err),
      );
      return false;
    }
  }

  return {
    awaitingKind,
    park,
    parkDraft: () => {
      const key = parkKey(park());
      const { key: heldFor, draft } = held();
      return key !== null && key === heldFor ? draft : NO_DRAFT;
    },
    patchParkDraft,
    clearParkDraft,
    resolvePark: (messageId, settlement) => {
      const asked = new Set(
        deps.messages
          .find((m) => m.id === messageId)
          ?.blocks?.flatMap((b) =>
            b.kind === "approval"
              ? [b.approval.toolCallId]
              : b.kind === "question"
                ? [b.question.toolCallId]
                : [],
          ),
      );
      return submitDecisions(messageId, settlement, (m) => {
        // Every call of the park goes, or the dock would stay up over a run that has
        // resumed; the run may have stopped on a new one by now, which stays. A question
        // stays as the transcript's row, carrying what was said in the labels the operator
        // was offered, as `question.answered` will.
        const answered = new Map(
          (settlement.answers ?? []).map((a) => [a.tool_call_id, a.replies]),
        );
        for (const b of m.blocks ?? [])
          if (b.kind === "question" && !isAnswered(b.question)) {
            const replies = answered.get(b.question.toolCallId);
            // Only where there is something to show: a call that parsed to no questions
            // would otherwise be kept as a card with a heading and nothing under it.
            if (replies && b.question.questions.length > 0)
              b.question.answers = b.question.questions.map((q, i) => ({
                question: q.question,
                selections: replies[i]?.selections ?? [],
                text: replies[i]?.text,
              }));
          }
        if (m.blocks)
          m.blocks = m.blocks.filter(
            (b) =>
              !(b.kind === "approval" && asked.has(b.approval.toolCallId)) &&
              !(
                b.kind === "question" &&
                asked.has(b.question.toolCallId) &&
                !isAnswered(b.question)
              ),
          );
        clearParkDraft();
      });
    },
    resolveHostCommands: async (messageId, decisions) => {
      await submitDecisions(messageId, { decisions }, (m) => {
        for (const d of decisions)
          settleDecision(m, d.tool_call_id, d.approved);
      });
    },
  };
}
