import { createMemo, createSignal, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Chip, confirmThen, Icon } from "~/ui";
import { couldnt } from "../couldnt";
import { fetchGrants, revokeGrant } from "../data";
import { createSettled } from "~/lib/settled";
import { whileShown } from "../whileShown";
import { StatRow } from "./StatRow";
import type { ApprovalGrant } from "../model";

/** The tools the operator allowed to skip the approval prompt for the rest of this thread,
 *  as one row of its stats panel; nothing when there are none. Re-reads when the thread
 *  changes or `revalidate` ticks. */
export function ConversationGrants(props: {
  conversationId: () => string | null;
  revalidate?: () => unknown;
}): JSX.Element {
  // Tag the grants with their conversation: on a thread switch the settled value stays
  // the previous thread's until the re-read lands, and a click would revoke against the
  // now-current (wrong) conversation.
  //
  // The fetcher swallows its own failure: this panel is portalled outside the
  // transcript's boundary, so a rejected read would take the whole chat screen down.
  // The next decision re-ticks `revalidate` and the row comes back.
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
      during: whileShown(id),
      detail:
        "You will be asked again the next time this thread calls this tool.",
      confirmLabel: "Stop auto-approving",
      run: async () => {
        await revokeGrant(id, grant.toolName);
        setTick((n) => n + 1);
      },
      success: `Stopped auto-approving ${name}`,
      failure: (err) => couldnt(`stop auto-approving ${name}`, err),
    });
  }

  return (
    <Show when={items().length > 0}>
      <StatRow
        label="Auto-approved"
        value={items().length}
        hint="Tools and commands you allowed to run without asking again in this thread. Click one to stop auto-approving it."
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
