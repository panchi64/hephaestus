import { For, Show, createMemo } from "solid-js";
import type { JSX } from "@solidjs/web";
import type { ContextMenuApi } from "~/ui";
import { isRetitling } from "../conversationActions";
import { isPinned, titleReveals } from "../data";
import { railActivity } from "../runState";
import type { SessionNesting } from "../sessionGroups";
import { SessionRow } from "./SessionRow";
import { ThreadLog, createThreadFold } from "./ThreadLog";

export interface SessionRowsProps {
  nesting: SessionNesting;
  currentId: string | null;
  menu: ContextMenuApi;
  onSelect: (id: string) => void;
  unread?: (id: string) => boolean;
}

/** A component, not a shared JSX value, so each section renders its own DOM nodes. */
export function SessionRows(props: SessionRowsProps): JSX.Element {
  const childrenOf = (id: string) => props.nesting.childrenOf(id);
  // Iterated by id: each refetch mints new summaries, which would remount every row.
  const rootIds = createMemo(() => props.nesting.roots.map((s) => s.id));
  return (
    <For each={rootIds()}>
      {(id) => (
        <Show when={props.nesting.byId.get(id)}>
          {(s) => {
            const threads = () => childrenOf(id);
            const fold = createThreadFold(
              threads,
              childrenOf,
              () => props.currentId,
            );
            return (
              <>
                <SessionRow
                  id={id}
                  title={s().title}
                  selected={id === props.currentId}
                  pinned={isPinned(id)}
                  unread={props.unread?.(id)}
                  reveal={titleReveals[id]}
                  retitling={isRetitling(id)}
                  activity={railActivity(s()).activity}
                  awaitingKind={railActivity(s()).awaitingKind}
                  lastOutcome={s().lastOutcome}
                  updatedAt={s().updatedAt}
                  onOpen={() => props.onSelect(id)}
                  onContextMenu={(e) => props.menu.openAt(e, id)}
                  menuTrigger={props.menu.triggerProps(id)}
                  menuOpen={props.menu.isOpen(id)}
                  fold={
                    threads().length > 0
                      ? {
                          open: fold.open(),
                          onToggle: fold.toggle,
                          label: `Sub-agent threads of ${s().title}`,
                        }
                      : undefined
                  }
                />
                <Show when={threads().length > 0}>
                  <div data-thread-log="">
                    <ThreadLog
                      threads={threads()}
                      open={fold.open()}
                      childrenOf={childrenOf}
                      currentId={props.currentId}
                      onSelect={props.onSelect}
                    />
                  </div>
                </Show>
              </>
            );
          }}
        </Show>
      )}
    </For>
  );
}
