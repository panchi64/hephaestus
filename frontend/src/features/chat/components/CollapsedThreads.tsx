import { For, createMemo } from "solid-js";
import type { JSX } from "@solidjs/web";
import { RailIconButton, Tooltip, type RailRowState } from "~/ui";
import type { ChatSummary } from "../model";
import { railActivity, resolveRunState } from "../runState";
import { ROW_STATE } from "./SessionRow";

/** The most squares the strip draws; beyond it the list is a scroll away. */
const LIMIT = 12;

/** The folded rail's body: new thread, search, and the threads worth a glance as
 *  their state squares. A thread earns a square by being open, live, waiting, failed
 *  or unread; an idle thread the operator has seen is a click on the search away. */
export function CollapsedThreads(props: {
  sessions: ChatSummary[] | undefined;
  currentId: string | null;
  unread: (id: string) => boolean;
  onSelect: (id: string) => void;
  onNew: () => void;
  onSearch: () => void;
}): JSX.Element {
  const stateOf = (s: ChatSummary): RailRowState => {
    const run = resolveRunState(railActivity(s).activity, s.lastOutcome);
    return run ? ROW_STATE[run] : "idle";
  };
  const notable = createMemo(() =>
    (props.sessions ?? [])
      .filter(
        (s) =>
          s.id === props.currentId ||
          stateOf(s) !== "idle" ||
          props.unread(s.id),
      )
      .slice(0, LIMIT),
  );

  return (
    <div class="scrollbar-thin flex min-h-0 flex-1 flex-col items-center gap-0.5 overflow-y-auto p-2">
      <RailIconButton icon="plus" label="New thread" onClick={props.onNew} />
      <RailIconButton
        icon="search"
        label="Search threads"
        onClick={props.onSearch}
      />
      <For each={notable()}>
        {(s) => (
          <Tooltip label={s.title} side="right" class="block">
            <button
              type="button"
              aria-label={s.title}
              aria-current={s.id === props.currentId ? "true" : undefined}
              class="heph-rail-row"
              data-compact=""
              data-state={stateOf(s) === "idle" ? undefined : stateOf(s)}
              data-tone={
                stateOf(s) === "waiting"
                  ? railActivity(s).awaitingKind
                  : undefined
              }
              data-selected={s.id === props.currentId ? "" : undefined}
              data-unread={props.unread(s.id) ? "" : undefined}
              onClick={() => props.onSelect(s.id)}
            >
              <span class="heph-rail-glyph" aria-hidden="true" />
            </button>
          </Tooltip>
        )}
      </For>
    </div>
  );
}
