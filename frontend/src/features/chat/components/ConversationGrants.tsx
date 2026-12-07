import { createMemo, createSignal, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Chip, confirmThen, Icon } from "~/ui";
import { fetchGrants, revokeGrant } from "../data";
import { createSettled } from "~/lib/settled";
import { StatRow } from "./StatRow";
import type { ApprovalGrant } from "../model";

/** The conversation's active auto-approval grants — what the operator allowed to
 *  skip the per-call approval prompt for the rest of this thread, each named by its
 *  tool. Renders nothing when
 *  there are none, and carries no band of its own: it is one row of the conversation's
 *  stats panel, which owns the layout.
 *
 *  **It lives behind Stats, not on the row under the composer.** It was a count on that
 *  line with the chips one popover further away, and before that a run of chips inline —
 *  the widest thing the old status band carried. Either way it was a per-thread setting
 *  parked among the glance items, and the line it sat in is now kept for what changes
 *  turn to turn. In the panel the operator has already opened, the chips can sit in the
 *  open: that *is* the place you go when "am I still auto-approving anything?" matters.
 *
 *  Re-reads when the thread changes or the `revalidate` accessor ticks (e.g. a grant
 *  was just recorded). */
export function ConversationGrants(props: {
  conversationId: () => string | null;
  revalidate?: () => unknown;
}): JSX.Element {
  // Tag the grants with the conversation they belong to. On a thread switch the settled
  // value stays the *previous* thread's until the re-read lands; without the tag the
  // panel would show stale chips and a click would revoke against the now-current
  // (wrong) conversation.
  //
  // The fetcher swallows its own failure rather than rejecting. This row is a
  // secondary read in a portalled panel, outside the transcript's boundary: a
  // rejected read would take the whole chat screen down with it. An unreachable
  // grants endpoint should cost the operator the row, nothing more — the next
  // decision re-ticks `revalidate` and it comes back.
  const [tick, setTick] = createSignal(0);
  const read = createMemo(async () => {
    props.revalidate?.();
    tick();
    const id = props.conversationId();
    return {
      id,
      items: id
        ? await fetchGrants(id).catch(() => [] as ApprovalGrant[])
        : ([] as ApprovalGrant[]),
    };
  });
  const grants = createSettled(read);

  const current = () => {
    const g = grants.value();
    return g && g.id === props.conversationId() ? g : undefined;
  };
  const items = (): ApprovalGrant[] => current()?.items ?? [];

  const label = (g: ApprovalGrant) => g.toolName;

  function revoke(grant: ApprovalGrant) {
    const id = current()?.id;
    if (!id) return;
    const name = label(grant);
    void confirmThen({
      title: `Stop auto-approving ${name}?`,
      detail:
        "The agent will pause and ask for approval the next time it calls this tool in this conversation.",
      confirmLabel: "Revoke",
      cancelLabel: "Cancel",
      tone: "alert",
      run: async () => {
        await revokeGrant(id, grant.toolName);
        setTick((n) => n + 1);
      },
      success: `Stopped auto-approving ${name}.`,
      failure: "Unable to revoke the grant.",
    });
  }

  return (
    <Show when={items().length > 0}>
      <StatRow
        label="Auto-approved"
        value={items().length}
        hint="Tools and commands you allowed to run without asking again in this conversation. Click one to stop auto-approving it."
      >
        <div class="flex flex-wrap gap-2">
          <For each={items()}>
            {(g) => (
              <Chip leading="check" onClick={() => revoke(g)}>
                <span class="inline-flex items-center gap-1">
                  {label(g)}
                  <Icon name="close" size={12} />
                </span>
              </Chip>
            )}
          </For>
        </div>
      </StatRow>
    </Show>
  );
}
