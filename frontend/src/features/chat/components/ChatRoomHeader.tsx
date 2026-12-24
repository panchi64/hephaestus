import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  Frames,
  Icon,
  Menu,
  Text,
  TypewriterText,
  type MenuItem,
} from "~/ui";
import { plural } from "~/lib/format";
import { REVEAL_SPEED_MS, pendingCount } from "../data";
import { TURN_LOCK_HINT } from "../turnLock";
import type { ChatViewport } from "../useChatViewport";
import type { BranchState } from "../data";
import { BranchChip } from "./BranchChip";
import { ViewportSurfaceBar } from "./ViewportSurfaceBar";

/** The session menu's thread-level actions. */
export interface ChatRoomHeaderActions {
  rename: () => void;
  retitle: () => void;
  compact: () => void;
  openBrowser: () => void;
  copy: () => void;
  remove: () => void;
}

export interface ChatRoomHeaderProps {
  title: () => string;
  /** A title the backend has just written, for the typewriter reveal. */
  reveal: () => string | undefined;
  /** A staged worktree thread's directory, `parent/name`. Saved threads show a branch
   *  chip instead. */
  workspaceHint: () => string | undefined;
  /** The thread is being titled. */
  working: () => boolean;
  conversationId: () => string | null;
  messageCount: () => number;
  /** A hand-started fold is running. */
  compacting: () => boolean;
  turnLive: () => boolean;
  viewport: ChatViewport;
  /** Shared with the Diff surface. */
  branch: () => BranchState | null | undefined;
  actions: ChatRoomHeaderActions;
}

/** No fill: it overlays the transcript, which fades beneath it through its own mask. */
export function ChatRoomHeader(props: ChatRoomHeaderProps): JSX.Element {
  return (
    // `items-center`: the title block can be two lines tall.
    <header
      data-strip=""
      class="flex h-strip items-center justify-between gap-3 border-b border-line-strong px-6"
    >
      <span class="flex min-w-0 flex-col">
        <span class="flex min-w-0 items-center gap-2">
          <Show
            when={props.reveal()}
            fallback={
              <Text as="h1" variant="title" tone="bright" truncate>
                {props.title()}
              </Text>
            }
          >
            {(title) => (
              <TypewriterText
                variant="title"
                tone="bright"
                text={title()}
                speed={REVEAL_SPEED_MS}
                // Clamped like the static title, or a long name overflows while typing out.
                class="truncate"
              />
            )}
          </Show>
          <Show when={props.working()}>
            <Frames class="shrink-0 text-info" />
          </Show>
        </span>
        <Show when={props.workspaceHint()}>
          {(hint) => (
            <span class="flex min-w-0 items-center gap-2">
              <Icon name="library" size={12} class="shrink-0 text-mark" />
              <Text variant="micro" tone="dim" class="min-w-0 truncate">
                {hint()}
              </Text>
            </span>
          )}
        </Show>
      </span>
      <div class="flex shrink-0 items-center gap-2">
        {/* Renders nothing without a worktree (the backend answers 404). */}
        <BranchChip
          branch={props.branch}
          onOpen={() => props.viewport.toggleSurface("diff")}
        />
        {/* Changes already in the operator's working copy and not put back. */}
        <Show when={pendingCount(props.viewport.changes())}>
          {(count) => (
            <Button
              variant="ghost"
              leading="edit"
              onClick={() => props.viewport.toggleSurface("diff")}
              aria-label={`Review ${plural(count(), "file")} this thread changed in your projects`}
            >
              {count()} changed
            </Button>
          )}
        </Show>
        <ViewportSurfaceBar viewport={props.viewport} />
        <Menu
          trigger={
            <Button
              variant="ghost"
              leading="more"
              iconSize={16}
              aria-label="Thread actions"
            />
          }
          items={
            [
              {
                label: "Rename thread",
                icon: "edit",
                disabled: !props.conversationId(),
                onSelect: props.actions.rename,
              },
              {
                label: "Regenerate title",
                icon: "refresh",
                disabled: !props.conversationId(),
                onSelect: props.actions.retitle,
              },
              {
                label: "Compact now",
                icon: "layers",
                pending: props.compacting(),
                // Don't guess from length whether compacting would take anything: the backend
                // knows how many turns it retains, and says so when it declines.
                disabled:
                  !props.conversationId() ||
                  props.messageCount() === 0 ||
                  props.turnLive(),
                hint: props.turnLive()
                  ? TURN_LOCK_HINT
                  : "There is nothing in this thread to compact yet.",
                onSelect: props.actions.compact,
              },
              {
                label: props.viewport.browser.active()
                  ? "Show browser"
                  : "Open browser",
                icon: "browser",
                // The browser session belongs to the thread.
                disabled: !props.conversationId(),
                onSelect: props.actions.openBrowser,
              },
              {
                label: "Copy thread",
                icon: "copy",
                disabled: props.messageCount() === 0,
                onSelect: props.actions.copy,
              },
              {
                label: "Delete thread",
                icon: "trash",
                danger: true,
                disabled: !props.conversationId() || props.turnLive(),
                hint: TURN_LOCK_HINT,
                onSelect: props.actions.remove,
              },
            ] satisfies MenuItem[]
          }
        />
      </div>
    </header>
  );
}
