import { createSignal } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Checkbox } from "~/ui";
import type { ApprovalDecision } from "../model";

/** The opt-in to a standing yes, by tool name as the backend records it: two calls to one tool
 *  share one grant. The backend owns how long it lasts (`approval_grant_ttl_s`). `initial`
 *  names the tools already opted in. */
export function createGrantToggle(initial: string[] = []) {
  const [allowed, setAllowed] = createSignal<Record<string, boolean>>(
    Object.fromEntries(initial.map((tool) => [tool, true])),
  );
  const set = (tool: string, allow: boolean) =>
    setAllowed((a) => ({ ...a, [tool]: allow }));
  const isAllowed = (tool: string) => allowed()[tool] ?? false;
  // A standing yes travels only when the call is both approved and opted in.
  const scope = (tool: string, approved: boolean): ApprovalDecision["scope"] =>
    approved && isAllowed(tool) ? "conversation" : "once";
  return { isAllowed, set, scope };
}

/** The opt-in grant control: one label and shape for every approval surface. It says what
 *  a grant is, a standing yes to this tool for this thread; a once-only call offers none
 *  (`approvalCautions.offersGrant`). */
export function ConversationGrantToggle(props: {
  checked: boolean;
  disabled?: boolean;
  onChange: (allow: boolean) => void;
}): JSX.Element {
  return (
    <Checkbox
      label="Don't ask again for this tool in this thread"
      checked={props.checked}
      disabled={props.disabled}
      onChange={props.onChange}
    />
  );
}
