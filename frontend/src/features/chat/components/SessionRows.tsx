import { For, Show, createMemo } from "solid-js";
import type { JSX } from "@solidjs/web";
import type { ContextMenuApi } from "~/ui";
import { isRetitling } from "../conversationActions";
import { isPinned, titleReveals } from "../data";
import type { ChatSummary } from "../model";
import { railActivity } from "../runState";
import { SessionRow } from "./SessionRow";
import { ThreadLog, createThreadFold } from "./ThreadLog";

export interface SessionRowsProps {
  sessions: ChatSummary[];
  currentId: string | null;
  menu: ContextMenuApi;
  onSelect: (id: string) => void;
  unread?: (id: string) => boolean;
}

/** A component, not a shared JSX value, so each section renders its own DOM nodes. */
export function SessionRows(props: SessionRowsProps): JSX.Element {
  // An agent thread nests under its parent only when the parent is listed here.
  const listed = createMemo(() => new Set(props.sessions.map((s) => s.id)));
  const childrenOf = (id: string) =>
    props.sessions.filter((s) => s.parentId === id && s.id !== id);
  const top = createMemo(() =>
    props.sessions.filter((s) => !s.parentId || !listed().has(s.parentId)),
  );
  // Iterated by id: each refetch mints new summaries, which would remount every row.
  const topIds = createMemo(() => top().map((s) => s.id));
  const byId = createMemo(
    () => new Map(props.sessions.map((s) => [s.id, s] as const)),
  );
  return (
    <For each={topIds()}>
      {(id) => (
        <Show when={byId().get(id)}>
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
