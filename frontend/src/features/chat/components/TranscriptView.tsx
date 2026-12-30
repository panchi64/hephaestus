import { For, Match, Show, Switch, createEffect, createMemo } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  ErrorBoundary,
  ErrorState,
  ListGroupHeader,
  LoadingText,
} from "~/ui";
import { dayLabel } from "~/lib/format";
import { useNow } from "~/lib/useNow";
import { dayBreaks } from "../dayBreaks";
import type { HistoryStatus } from "../historyStatus";
import { consumeFoldAnchor, pendingFoldAnchor } from "../foldAnchor";
import type { ConversationActions } from "../conversationActions";
import type { createChatStream } from "../stream/chatStream";
import type { TranscriptFollow } from "../transcriptScroll";
import type { ChatViewport } from "../useChatViewport";
import { messageEdit, type MessageEdit } from "../messageEdits";
import { screenshotIndex } from "../screenshots";
import { createWorkPlacement } from "../workPlacement";
import { TranscriptContexts } from "./TranscriptContexts";
import { InboxRows } from "./InboxRows";
import { MessageItem } from "./MessageItem";

export interface TranscriptViewProps {
  stream: ReturnType<typeof createChatStream>;
  viewport: ChatViewport;
  actions: ConversationActions;
  scroll: TranscriptFollow;
  conversationId: () => string | null;
  history: () => HistoryStatus;
  /** Why the history could not be read, in the backend's words. */
  historyError: () => string | undefined;
  onRetryHistory: () => void;
  onWithdrawQueued: (messageId: string) => void;
  /** See `QueuedEditDeps.returnTo`. */
  returnTo: () => (text: string) => void;
  /** Shared with the composer dock so the two agree. */
  measure: string;
  /** Px height of the title block laid over the top of this scroll region. */
  insetTop: () => number;
  /** Shown for a thread with nothing said in it. */
  empty: JSX.Element;
}

/** Only tail turns animate on open: the rest are off screen and would cost frames. */
const ARRIVING_TAIL = 8;

export function TranscriptView(props: TranscriptViewProps): JSX.Element {
  const screenshots = createMemo(() => screenshotIndex(props.stream.messages));
  // The stream's thread, not the room's: the rows are its messages.
  const editOf = (messageId: string): MessageEdit | undefined => {
    const id = props.stream.conversationId();
    return id === null ? undefined : messageEdit(id, messageId);
  };

  // Ticks so "today" rolls over on a thread left open overnight.
  const now = useNow(60_000);
  const breaks = createMemo(() => dayBreaks(props.stream.messages, now()));

  // Turns before the newest fold are dimmed. An in-flight fold is skipped: it sits at the
  // tail and would dim turns it keeps verbatim.
  const foldedThrough = createMemo(() => {
    let last = -1;
    props.stream.messages.forEach((m, i) => {
      if (m.role === "compaction" && !m.compaction) last = i;
    });
    return last;
  });

  // Scrolls to a settled fold (see `foldAnchor.ts`) through the follow, or a pinned follow
  // would jump back to the bottom.
  createEffect(pendingFoldAnchor, (id) => {
    if (id === null) return;
    consumeFoldAnchor();
    // One frame later: the splice that seated the turn has to render first.
    requestAnimationFrame(() => {
      const el = props.scroll.scrollToMessage(id);
      if (!el) return;
      el.classList.add("heph-flash");
      setTimeout(() => el.classList.remove("heph-flash"), 3000);
    });
  });

  const work = createWorkPlacement();

  return (
    <TranscriptContexts
      sending={props.stream.sending}
      screenshots={screenshots}
      workPlacement={work.placement}
    >
      <div class="relative flex min-h-0 flex-1 flex-col">
        <div
          ref={(el) => {
            props.scroll.ref(el);
            work.paneRef(el);
          }}
          tabindex={-1}
          onScroll={() => props.scroll.onScroll()}
          /* The vertical padding must match the mask's insets. The mask makes this a backdrop
             root. Native anchoring is off: `transcriptScroll.ts` keeps its own. */
          class="scrollbar-thin min-h-0 flex-1 overflow-y-auto px-10 outline-none transition-colors [overflow-anchor:none]"
          style={{
            "padding-top": `calc(${props.insetTop()}px + var(--scroll-fade-band))`,
            "scroll-padding-top": `calc(${props.insetTop()}px + var(--scroll-fade-band))`,
            "padding-bottom": "var(--scroll-fade-band)",
            "mask-image": `linear-gradient(to bottom, transparent ${props.insetTop()}px, black calc(${props.insetTop()}px + var(--scroll-fade-band)), black calc(100% - var(--scroll-fade-band)), transparent)`,
          }}
        >
          {/* A send's reserved room goes on this wrapper, not on the observed content. */}
          <div
            ref={work.columnRef}
            class={props.measure}
            style={{
              "min-height":
                props.scroll.room() === null
                  ? undefined
                  : `${props.scroll.room()}px`,
            }}
          >
            <div ref={props.scroll.contentRef}>
              {/* Keeps the composer and typed text alive if the message tree throws. */}
              <ErrorBoundary
                message="Couldn't draw this thread"
                resetKey={props.conversationId}
              >
                <Show
                  when={props.stream.messages.length}
                  fallback={
                    <Switch fallback={props.empty}>
                      <Match when={props.history() === "loading"}>
                        <div class="px-4 py-8 text-center">
                          <LoadingText label="Loading thread" />
                        </div>
                      </Match>
                      <Match when={props.history() === "error"}>
                        <ErrorState
                          message="Couldn't load this thread"
                          hint={props.historyError()}
                          onRetry={props.onRetryHistory}
                        />
                      </Match>
                    </Switch>
                  }
                >
                  <For each={props.stream.messages}>
                    {(message, index) => (
                      <>
                        {/* A sibling of the turn, never a wrapper around it: the scroll
                          code reads turns as direct children of the content node. */}
                        <Show when={breaks().has(message.id)}>
                          {/* Aligns to the turns' text edge and clears the control row above. */}
                          <div class="px-1 pt-3">
                            <ListGroupHeader
                              variant="plate"
                              label={dayLabel(message.createdAt, now())}
                            />
                          </div>
                        </Show>
                        <MessageItem
                          message={message}
                          arriving={
                            index() >=
                            props.stream.messages.length - ARRIVING_TAIL
                          }
                          dimmed={index() < foldedThrough()}
                          onResolveHostCommands={
                            props.stream.resolveHostCommands
                          }
                          onRegenerate={() =>
                            void props.stream.regenerate(message.id)
                          }
                          onContinue={() =>
                            void props.stream.continueTurn(message.id)
                          }
                          onCompactAndRetry={() =>
                            void props.stream.compactAndContinue(message.id)
                          }
                          compacting={props.stream.compacting()}
                          editOf={editOf}
                          onEditMessage={(id, text) =>
                            props.stream.edit(id, text)
                          }
                          onSwitchVersion={(id, i) =>
                            void props.stream.switchVersion(id, i)
                          }
                          onTogglePin={() =>
                            void props.stream.toggleMessagePin(message.id)
                          }
                          onOpenInView={props.viewport.openViewTo}
                          viewItems={props.viewport.items}
                          seenKey={() =>
                            props.viewport.state().seen.view ?? null
                          }
                          onReattach={() => {
                            if (message.runId)
                              void props.stream.reattachRun(message.runId, {
                                fromSeq: props.stream.lastSeq(),
                              });
                          }}
                          onRewind={() => void props.stream.rewind(message.id)}
                          onPutBack={() =>
                            void props.actions.putBack(message.id)
                          }
                          onFork={() => void props.actions.fork(message.id)}
                          onDelete={() =>
                            void props.actions.removeMessage(message.id)
                          }
                        />
                      </>
                    )}
                  </For>
                </Show>
                <InboxRows
                  inbox={props.stream.inbox()}
                  onEdit={(id, text) => void props.stream.editQueued(id, text)}
                  onWithdraw={(id) => props.onWithdrawQueued(id)}
                  onHold={(id, held) => void props.stream.holdQueued(id, held)}
                  returnTo={props.returnTo}
                />
              </ErrorBoundary>
              <div ref={props.scroll.endRef} aria-hidden="true" />
            </div>
          </div>
        </div>
        <Show when={props.scroll.showJump()}>
          <Button
            variant="default"
            size="sm"
            leading="chevron-down"
            onClick={props.scroll.followLatest}
            // `bottom-8` clears the dock's fade band over this region's last 28px.
            class="absolute bottom-8 left-1/2 -translate-x-1/2 bg-surface"
          >
            {props.scroll.newBelow() ? "New text below" : "Jump to latest"}
          </Button>
        </Show>
      </div>
    </TranscriptContexts>
  );
}
