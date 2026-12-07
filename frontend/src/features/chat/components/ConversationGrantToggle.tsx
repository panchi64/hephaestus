import { createSignal } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Checkbox } from "~/ui";
import type { ApprovalDecision } from "../model";

/** Shared opt-in state for "auto-approve this tool for the rest of the conversation",
 *  used by every approval surface so the signal and the scope mapping live in one place.
 *
 *  Keyed by tool name, the shape the backend records: two deferred calls to one tool share
 *  one opt-in and produce one grant. The grant's real lifetime is backend-owned
 *  (`approval_grant_ttl_s`); this only requests one. */
export function createGrantToggle() {
  const [allowed, setAllowed] = createSignal<Record<string, boolean>>({});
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
      label="Don't ask again for this tool in this conversation"
      checked={props.checked}
      disabled={props.disabled}
      onChange={props.onChange}
    />
  );
}
