import { For, Match, Show, Switch, createSignal, onSettled } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  Chip,
  Icon,
  Markdown,
  ScrollFade,
  Stack,
  Text,
  Textarea,
  cx,
} from "~/ui";
import { openStatsDialog } from "~/features/observability";
import { hostLabel, longTimestamp } from "~/lib/format";
import { CONTEXT_OVERFLOW_DETAIL } from "~/lib/stream";
import type {
  ApprovalDecision,
  ChatMessage,
  Citation,
  ContentPart,
} from "../model";
import { hasLayers as turnHasLayers } from "../blocks";
import { stopMarker } from "../data/stopMarker";
import { TURN_LOCK_HINT, useTurnLocked } from "../turnLock";
import type { ViewItem } from "../viewport/viewItems";
import { TURN_GAP } from "./BlockRow";
import { CompactionTurn } from "./CompactionTurn";
import { EnvelopeRow } from "./EnvelopeRow";
import { SubagentReport } from "./SubagentReport";
import { MessageActions, TURN_REVEAL_CLASS } from "./MessageActions";
import { MessageAttachments } from "./MessageAttachments";
import { MessageFileRefs } from "./MessageFileRefs";
import { TurnBlocks } from "./TurnBlocks";
import { TurnProgressRail } from "./TurnProgressRail";

export interface MessageItemProps {
  message: ChatMessage;
  onResolveHostCommands?: (
    messageId: string,
    decisions: ApprovalDecision[],
  ) => void | Promise<void>;
  onRegenerate?: () => void;
  onEditMessage?: (id: string, text: string) => void | Promise<boolean>;
  /** Deletes this turn and everything after it. */
  onDelete?: () => void;
  /** Rewinds to and including this turn. */
  onRewind?: () => void;
  /** Puts back what this turn changed in the project folders. */
  onPutBack?: () => void;
  onFork?: () => void;
  onSwitchVersion?: (id: string, index: number) => void;
  onTogglePin?: () => void;
  onOpenInView?: (key: string) => void;
  onReattach?: () => void;
  onContinue?: () => void;
  /** Offered only for a request refused as too large. */
  onCompactAndRetry?: () => void;
  /** A second press during a fold would resend the oversized request. */
  compacting?: boolean;
  viewItems?: () => ViewItem[];
  seenKey?: () => string | null;
  /** Above the newest compaction divider, so no longer replayed to the model. */
  dimmed?: boolean;
  /** Read once; default true. */
  arriving?: boolean;
}
export function MessageItem(props: MessageItemProps): JSX.Element {
  return (
    // Two nodes: `heph-message-in` opacity would outrank `dimmed`. Hover and focus raise the
    // turn so its control row isn't covered by the next turn.
    <div
      data-message-id={props.message.id}
      class={cx(
        "relative hover:z-10 focus-within:z-10",
        props.dimmed && "opacity-50",
      )}
    >
      {/* Set once at creation: removing the arrival class mid-animation would snap the turn in. */}
      <div
        ref={(el) => {
          if (props.arriving ?? true) el.classList.add("heph-message-in");
        }}
      >
        <Switch
          fallback={
            <AssistantTurn
              message={props.message}
              onResolveHostCommands={props.onResolveHostCommands}
              onRegenerate={props.onRegenerate}
              onDelete={props.onDelete}
              onRewind={props.onRewind}
              onPutBack={props.onPutBack}
              onFork={props.onFork}
              onSwitchVersion={props.onSwitchVersion}
              onTogglePin={props.onTogglePin}
              onOpenInView={props.onOpenInView}
              onReattach={props.onReattach}
              onContinue={props.onContinue}
              onCompactAndRetry={props.onCompactAndRetry}
              compacting={props.compacting}
              viewItems={props.viewItems}
              seenKey={props.seenKey}
            />
          }
        >
          <Match when={props.message.role === "compaction"}>
            <CompactionTurn message={props.message} />
          </Match>
          <Match when={props.message.role === "subagent"}>
            <SubagentReport message={props.message} />
          </Match>
          <Match when={props.message.role === "notice"}>
            <EnvelopeRow
              variant="notice"
              kind={props.message.notice}
              body={props.message.content}
            />
          </Match>
          <Match when={props.message.role === "user"}>
            <UserTurn
              message={props.message}
              onEditMessage={props.onEditMessage}
              onDelete={props.onDelete}
              onFork={props.onFork}
              onSwitchVersion={props.onSwitchVersion}
              onTogglePin={props.onTogglePin}
              onContinue={props.onContinue}
              onCompactAndRetry={props.onCompactAndRetry}
              compacting={props.compacting}
            />
          </Match>
        </Switch>
        {/* A turn these rows opened, stopped with nothing written, has no other row to mark. */}
        <Show
          when={
            props.message.blocked &&
            (props.message.role === "subagent" ||
              props.message.role === "notice")
          }
        >
          <div class="px-2 py-1.5">
            <BlockedFooter
              detail={props.message.blockedDetail}
              onContinue={props.onContinue}
              onCompactAndRetry={props.onCompactAndRetry}
              compacting={props.compacting}
            />
          </div>
        </Show>
      </div>
    </div>
  );
}

function VersionCycler(props: {
  message: ChatMessage;
  onSwitchVersion?: (id: string, index: number) => void;
}): JSX.Element {
  const count = () => props.message.versionCount ?? 1;
  const index = () => props.message.versionIndex ?? 0;
  const locked = useTurnLocked();
  const go = (next: number) => {
    const clamped = Math.max(0, Math.min(count() - 1, next));
    if (clamped !== index()) props.onSwitchVersion?.(props.message.id, clamped);
  };
  return (
    <Show when={count() > 1}>
      {/* Not a `Reveal` wrapper, which would change inline layout. */}
      <span class="heph-fade-in flex items-center gap-1">
        <Button
          variant="ghost"
          size="sm"
          leading="chevron-left"
          aria-label="Previous version"
          title={locked() ? TURN_LOCK_HINT : undefined}
          disabled={index() <= 0 || locked()}
          onClick={() => go(index() - 1)}
        />
        <Text variant="micro" tone="dim">
          {index() + 1}/{count()}
        </Text>
        <Button
          variant="ghost"
          size="sm"
          leading="chevron-right"
          aria-label="Next version"
          title={locked() ? TURN_LOCK_HINT : undefined}
          disabled={index() >= count() - 1 || locked()}
          onClick={() => go(index() + 1)}
        />
      </span>
    </Show>
  );
}

function PinMarker(props: { message: ChatMessage }): JSX.Element {
  return (
    <Show when={props.message.pinned}>
      <span class="text-nominal" aria-label="Pinned" title="Pinned">
        <Icon name="pin" size={12} />
      </span>
    </Show>
  );
}

/** Shown on whichever message carries the turn's `blocked_reason`. A request refused as too
 *  large, matched on the backend's exact detail string, also offers Compact and retry. */
function BlockedFooter(props: {
  detail: string | undefined;
  onContinue?: () => void;
  onCompactAndRetry?: () => void;
  compacting?: boolean;
}): JSX.Element {
  const overflowed = () => props.detail === CONTEXT_OVERFLOW_DETAIL;
  const marker = () => stopMarker(props.detail);
  return (
    <div class="flex flex-wrap items-center gap-2 text-warn">
      <Show when={!marker().byOperator}>
        <Icon name="warning" size={12} />
      </Show>
      <Text variant="micro" tone={marker().byOperator ? "dim" : "warn"}>
        {marker().text}
      </Text>
      <Show when={overflowed() && props.onCompactAndRetry}>
        {/* Must show pending: a second press skips the fold and resends the oversized request. */}
        <Button
          variant="ghost"
          size="sm"
          leading="layers"
          pending={props.compacting}
          onClick={() => props.onCompactAndRetry?.()}
        >
          Compact and retry
        </Button>
      </Show>
      <Show when={marker().resumable && props.onContinue}>
        <Button
          variant="ghost"
          size="sm"
          leading="play"
          onClick={() => props.onContinue?.()}
        >
          Continue
        </Button>
      </Show>
    </div>
  );
}

const USER_TURN_CLAMP_LINES = 12;

/** A long user turn clamps behind SHOW MORE; that state is deliberately not persisted. */
function UserText(props: { text: string; parts?: ContentPart[] }): JSX.Element {
  const [expanded, setExpanded] = createSignal(false);
  const [clampable, setClampable] = createSignal(false);
  let ref: HTMLDivElement | undefined;

  // Re-measured on resize: `Markdown` fills the node from its own effect, so it is empty at
  // mount.
  onSettled(() => {
    if (!ref) return;
    const measure = () => {
      // Skipped while expanded, or the flag would clear and remove the SHOW LESS control.
      if (!expanded()) setClampable(ref!.scrollHeight > ref!.clientHeight + 1);
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(ref);
    return () => ro.disconnect();
  });

  return (
    <div class="flex flex-col items-end gap-1 px-3.5 py-2.5">
      <div
        ref={ref}
        class={["relative w-full overflow-hidden", { hidden: !props.text }]}
        style={{
          "max-height": expanded()
            ? undefined
            : `calc(${USER_TURN_CLAMP_LINES} * 1.5em)`,
        }}
      >
        <Markdown class="text-left break-words text-bright!">
          {props.text}
        </Markdown>
        <Show when={clampable() && !expanded()}>
          <ScrollFade edge="bottom" ground="raised" />
        </Show>
      </div>
      <Show when={clampable()}>
        <Button
          variant="ghost"
          size="sm"
          onClick={() => setExpanded((v) => !v)}
          aria-expanded={expanded() ? "true" : "false"}
        >
          {expanded() ? "Show less" : "Show more"}
        </Button>
      </Show>
      {/* Text the operator did not write gets its own row. */}
      <For each={props.parts}>
        {(part) => (
          <div class="w-full text-left">
            <EnvelopeRow variant="part" part={part} scope="message" />
          </div>
        )}
      </For>
    </div>
  );
}

function UserTurn(props: {
  message: ChatMessage;
  onEditMessage?: MessageItemProps["onEditMessage"];
  onDelete?: () => void;
  onFork?: () => void;
  onSwitchVersion?: (id: string, index: number) => void;
  onTogglePin?: () => void;
  onContinue?: () => void;
  onCompactAndRetry?: () => void;
  compacting?: boolean;
}): JSX.Element {
  const m = () => props.message;
  const [editing, setEditing] = createSignal(false);
  const [draft, setDraft] = createSignal("");
  const startEdit = (): void => {
    setDraft(m().content);
    setEditing(true);
  };
  const cancel = (): void => {
    setEditing(false);
  };
  const save = async (): Promise<void> => {
    const text = draft().trim();
    if (!text) {
      setEditing(false);
      return;
    }
    // Stays open with the draft when the edit was not submitted.
    if ((await props.onEditMessage?.(m().id, text)) !== false)
      setEditing(false);
  };

  return (
    <div class="group flex flex-col items-end gap-1 px-4 py-3">
      <div
        class={cx(
          "relative border border-line-strong bg-raised",
          editing() ? "w-full max-w-[78%]" : "w-fit max-w-[78%]",
        )}
        title={longTimestamp(m().createdAt)}
      >
        {/* In the left margin: a shrink-to-fit block has no room for it. */}
        <time
          class={cx(
            "pointer-events-none absolute top-2.5 right-full mr-2 font-mono text-[10px] leading-none whitespace-nowrap text-dim",
            TURN_REVEAL_CLASS,
            "group-focus-within:opacity-100",
          )}
          datetime={m().createdAt}
        >
          {longTimestamp(m().createdAt)}
        </time>
        <Show when={!editing()}>
          <div class="absolute right-full bottom-0 mr-2">
            <MessageActions
              message={m()}
              onEdit={startEdit}
              onFork={props.onFork}
              onDelete={props.onDelete}
              onTogglePin={props.onTogglePin}
            />
          </div>
        </Show>
        <Show when={m().pinned || (m().versionCount ?? 1) > 1}>
          <div class="relative flex items-center justify-end gap-2 px-2.5 pt-[7px]">
            <PinMarker message={m()} />
            <VersionCycler
              message={m()}
              onSwitchVersion={props.onSwitchVersion}
            />
          </div>
        </Show>
        <Show
          when={editing()}
          fallback={
            <Show when={m().content || m().parts?.length}>
              <UserText text={m().content} parts={m().parts} />
            </Show>
          }
        >
          <div class="px-3.5 pt-1.5 pb-[11px]">
            <Textarea
              value={draft()}
              rows={3}
              onInput={(e) => setDraft(e.currentTarget.value)}
              aria-label="Edit message"
            />
            <div class="mt-1 flex justify-end gap-2">
              <Button variant="ghost" size="sm" onClick={cancel}>
                Cancel
              </Button>
              <Button
                variant="primary"
                size="sm"
                disabled={!draft().trim()}
                onClick={() => void save()}
              >
                Save
              </Button>
            </div>
          </div>
        </Show>
      </div>
      <Show when={!editing()}>
        <>
          <Show when={m().attachmentIds?.length}>
            <MessageAttachments ids={m().attachmentIds!} />
          </Show>
          <Show when={m().fileRefs?.length}>
            <MessageFileRefs paths={m().fileRefs!} />
          </Show>
          {/* A turn stopped with nothing written carries its marker on the prompt. */}
          <Show when={m().blocked}>
            <BlockedFooter
              detail={m().blockedDetail}
              onContinue={props.onContinue}
              onCompactAndRetry={props.onCompactAndRetry}
              compacting={props.compacting}
            />
          </Show>
        </>
      </Show>
    </div>
  );
}

const SOURCES_PREVIEW_COUNT = 3;

function SourcesRow(props: { citations: Citation[] }): JSX.Element {
  const [expanded, setExpanded] = createSignal(false);
  const hidden = () =>
    Math.max(props.citations.length - SOURCES_PREVIEW_COUNT, 0);
  const shown = () =>
    expanded()
      ? props.citations
      : props.citations.slice(0, SOURCES_PREVIEW_COUNT);

  return (
    <div class="flex flex-wrap items-center gap-2">
      <Text variant="plate" tone="dim">
        Sources
      </Text>
      <For each={shown()}>
        {(c, i) => (
          <Chip
            // A corpus passage has a locator, not an address, so it stays a static chip.
            href={c.url ?? undefined}
            title={
              c.url ? [c.title, c.url].filter(Boolean).join("\n") : c.title
            }
          >
            [{i() + 1}] {c.url ? hostLabel(c.url) : (c.ref ?? c.title ?? "")}
          </Chip>
        )}
      </For>
      <Show when={hidden() > 0}>
        <Button
          variant="ghost"
          size="sm"
          leading={expanded() ? "chevron-up" : "chevron-down"}
          onClick={() => setExpanded((v) => !v)}
        >
          {expanded() ? "Show less" : `+${hidden()} more`}
        </Button>
      </Show>
    </div>
  );
}

function AssistantTurn(props: {
  message: ChatMessage;
  onResolveHostCommands?: MessageItemProps["onResolveHostCommands"];
  onRegenerate?: MessageItemProps["onRegenerate"];
  onDelete?: MessageItemProps["onDelete"];
  onRewind?: MessageItemProps["onRewind"];
  onPutBack?: MessageItemProps["onPutBack"];
  onFork?: MessageItemProps["onFork"];
  onSwitchVersion?: MessageItemProps["onSwitchVersion"];
  onTogglePin?: MessageItemProps["onTogglePin"];
  onOpenInView?: MessageItemProps["onOpenInView"];
  onReattach?: MessageItemProps["onReattach"];
  onContinue?: MessageItemProps["onContinue"];
  onCompactAndRetry?: MessageItemProps["onCompactAndRetry"];
  compacting?: MessageItemProps["compacting"];
  viewItems?: MessageItemProps["viewItems"];
  seenKey?: MessageItemProps["seenKey"];
}): JSX.Element {
  const m = () => props.message;
  // undefined = each layer keeps its own default; true/false forces every layer open/closed.
  const [forceOpen, setForceOpen] = createSignal<boolean | undefined>(
    undefined,
  );
  const hasLayers = () => turnHasLayers(m().blocks);
  const toggleAll = () => setForceOpen((v) => !v);

  return (
    <div class="group relative px-4 py-3">
      <Stack gap={TURN_GAP}>
        <TurnProgressRail
          blocks={m().blocks}
          streaming={m().streaming}
          queued={m().queued}
        />
        <TurnBlocks
          blocks={m().blocks}
          streaming={m().streaming}
          forceOpen={forceOpen()}
          onResolveHostCommands={(decisions) =>
            props.onResolveHostCommands?.(m().id, decisions)
          }
          onOpenInView={props.onOpenInView}
          viewItems={props.viewItems}
          seenKey={props.seenKey}
          onTrace={() =>
            openStatsDialog("turns", {
              runId: m().runId ?? null,
              at: m().createdAt || null,
            })
          }
        />
        <Show when={m().citations?.length}>
          <SourcesRow citations={m().citations!} />
        </Show>
        <Show when={m().blocked}>
          <BlockedFooter
            detail={m().blockedDetail}
            onContinue={props.onContinue}
            onCompactAndRetry={props.onCompactAndRetry}
            compacting={props.compacting}
          />
        </Show>
        <Show when={m().detached}>
          <div class="flex items-center gap-2 text-alert">
            <Icon name="warning" size={12} />
            <Text variant="micro" tone="alert">
              Connection lost — the response may still be running.
            </Text>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => props.onReattach?.()}
            >
              Reconnect
            </Button>
          </div>
        </Show>
      </Stack>
      {/* Out of flow so revealing moves nothing; it overlaps the next turn, hence the hover
          raise in `MessageItem`. Without hover it takes its own line. */}
      <div class="absolute inset-x-4 top-full -mt-3 flex h-6 items-center gap-2 no-hover:static no-hover:mt-2">
        <MessageActions
          message={m()}
          onRegenerate={props.onRegenerate}
          onRewind={props.onRewind}
          onPutBack={props.onPutBack}
          onFork={props.onFork}
          onDelete={props.onDelete}
          onTogglePin={props.onTogglePin}
          extraItems={
            hasLayers()
              ? [
                  {
                    label: forceOpen() ? "Collapse all" : "Expand all",
                    icon: "layers",
                    onSelect: toggleAll,
                  },
                ]
              : undefined
          }
        />
        <PinMarker message={m()} />
        <VersionCycler message={m()} onSwitchVersion={props.onSwitchVersion} />
        <span
          class={cx(TURN_REVEAL_CLASS, "group-focus-within:opacity-100")}
          title={longTimestamp(m().createdAt)}
        >
          <Text variant="micro" tone="dim">
            <time datetime={m().createdAt}>{longTimestamp(m().createdAt)}</time>
          </Text>
        </span>
      </div>
    </div>
  );
}
