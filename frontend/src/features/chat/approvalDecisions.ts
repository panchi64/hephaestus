import type { Approval, ApprovalDecision } from "./model";

/** What the operator said to one call: the verdict, and what kind of no it was. */
export interface Answer {
  approved: boolean;
  /** Read only on a no. */
  intent: "deny" | "revise";
}

/** The keys that answer a lone call without the pointer. Printed on the buttons and
 *  bound by the host, so the hint and the binding cannot drift apart. */
export const ONE_CLICK_KEYS = { approve: "y", deny: "n" } as const;

/** Whether a park is a single yes-or-no, which a verdict settles without a submit. */
export function isOneClickPark(
  approvalCount: number,
  questionCount: number,
): boolean {
  return approvalCount === 1 && questionCount === 0;
}

/** Whether this answer, given to the lone call, is the whole decision. Asking for
 *  changes is the one answer that still needs words, so it waits for the note. */
export function settlesImmediately(answer: Answer): boolean {
  return answer.approved || answer.intent === "deny";
}

/** What the operator said, read back from the decisions `decisionsFor` made of it. */
export const answersOf = (
  decisions: ApprovalDecision[],
): Record<string, Answer> =>
  Object.fromEntries(
    decisions.map(({ tool_call_id, approved, intent }) => [
      tool_call_id,
      { approved, intent: intent ?? "deny" },
    ]),
  );

/** The tools those decisions ask a standing grant for. */
export const grantsIn = (
  approvals: Approval[],
  decisions: ApprovalDecision[],
): string[] =>
  approvals
    .filter(({ toolCallId }) =>
      decisions.some(
        (d) => d.tool_call_id === toolCallId && d.scope === "conversation",
      ),
    )
    .map(({ name }) => name);

/** The wire decisions for the calls answered so far. `scopeOf` is the grant opt-in for a
 *  call at the moment it is answered — the checkbox rides the same submission. */
export function decisionsFor(
  approvals: Approval[],
  given: Record<string, Answer>,
  scopeOf: (approval: Approval, approved: boolean) => ApprovalDecision["scope"],
): ApprovalDecision[] {
  return approvals
    .filter((a) => a.toolCallId in given)
    .map((a) => {
      const answer = given[a.toolCallId];
      return {
        tool_call_id: a.toolCallId,
        approved: answer.approved,
        scope: scopeOf(a, answer.approved),
        ...(answer.approved ? {} : { intent: answer.intent }),
      };
    });
}
