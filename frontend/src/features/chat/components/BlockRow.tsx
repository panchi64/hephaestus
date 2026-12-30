import { Match, Show, Switch } from "solid-js";
import type { JSX } from "@solidjs/web";
import type {
  ApprovalDecision,
  ContextBlock,
  HostCommandBlock,
  QuestionBlock,
  TextBlock,
  ThinkingBlock,
  ToolBlock,
  ViewLiveBlock,
  ViewVersionBlock,
} from "../model";
import { useAgentDirectory } from "../agentDirectory";
import { isLaunch, type BlockGroup } from "../blocks";
import {
  LIVE_KEY,
  snapshotKey,
  versionIcon,
  type ViewItem,
} from "../viewport/viewItems";
import { AgentLaunchRow } from "./AgentLaunchRow";
import { AnswerText } from "./AnswerText";
import { Branch, type BranchEdge } from "./Branch";
import { ContextInjectionCard } from "./ContextInjectionCard";
import { HostCommandCard } from "./HostCommandCard";
import { QuestionAnswerCard } from "./QuestionAnswerCard";
import { ReasoningBlock } from "./ReasoningBlock";
import { ToolCallCard } from "./ToolCallCard";
import {
  classifyViewItem,
  viewItemTimeLabel,
  viewItemVersionLabel,
  ViewChip,
} from "./ViewChip";

type Resolve = (decisions: ApprovalDecision[]) => void | Promise<void>;
const noop: Resolve = () => {};

/** `index` is the item's position in the View list, compared against the seen pointer. */
export interface ChipLookupEntry {
  item: ViewItem;
  index: number;
}

export interface RowHandlers {
  onResolveHostCommands?: Resolve;
  onOpenInView?: (key: string) => void;
  chipLookup?: Map<string, ChipLookupEntry>;
  /** A chip whose item index exceeds this renders NEW. */
  seenIndex?: number;
}

/** "none" for the first full-width row, "gap" after it. */
export type TopSpacing = "none" | "gap";

const LONE: BranchEdge = { first: true, last: true };

/** The vertical rhythm inside an assistant turn, in grid steps. */
export const TURN_GAP = 2;

/** Tailwind needs literal classes; the key type ties this to `TURN_GAP`. */
const TURN_GAP_MARGIN: Record<typeof TURN_GAP, string> = { 2: "mt-2" };

export function fullWidthTop(top?: TopSpacing): string | undefined {
  return top && top !== "none" ? TURN_GAP_MARGIN[TURN_GAP] : undefined;
}

/** With no matching item, `ViewChip` falls back to icon-derived defaults. */
function chipMeta(
  lookup: Map<string, ChipLookupEntry> | undefined,
  seenIndex: number | undefined,
  key: string,
): { kindWord?: string; meta?: string; isNew: boolean } {
  const entry = lookup?.get(key);
  if (!entry) return { isNew: false };
  return {
    kindWord: classifyViewItem(entry.item).word,
    meta: viewItemVersionLabel(entry.item) ?? viewItemTimeLabel(entry.item),
    isNew: entry.index > (seenIndex ?? -1),
  };
}

/** Parked approvals and waiting questions are absent: `ParkDock` renders them. An answered
 *  question is a result, so it renders full-width. */
export function BlockRow(
  props: {
    group: BlockGroup;
    /** The turn's live, trailing block. */
    active?: boolean;
    /** A message the turn is working on after, so not known yet to be the answer. */
    pending?: boolean;
    streaming?: boolean;
    forceOpen?: boolean;
    top?: TopSpacing;
    edge?: BranchEdge;
    /** The row is arriving, so its branch traces in. */
    trace?: boolean;
  } & RowHandlers,
): JSX.Element {
  const g = () => props.group;
  const directory = useAgentDirectory();
  return (
    <Switch>
      <Match when={g().kind === "text"}>
        {/* `data-live-answer` is what the transcript holds still while it streams. */}
        <div
          class={fullWidthTop(props.top)}
          data-live-answer={props.active && props.streaming ? "" : undefined}
        >
          <AnswerText
            text={(g().blocks[0] as TextBlock).text}
            active={props.active}
            pending={props.pending}
            streaming={props.streaming}
          />
        </div>
      </Match>
      <Match when={g().kind === "view_version"}>
        {(() => {
          const b = g().blocks[0] as ViewVersionBlock;
          const key = snapshotKey(b.snapshotId);
          const chip = () => chipMeta(props.chipLookup, props.seenIndex, key);
          return (
            <div class={fullWidthTop(props.top)}>
              <ViewChip
                icon={versionIcon(b.previewKind)}
                label={b.title || "Version"}
                kindWord={chip().kindWord}
                meta={chip().meta}
                isNew={chip().isNew}
                onOpen={() => props.onOpenInView?.(key)}
              />
            </div>
          );
        })()}
      </Match>
      <Match when={g().kind === "view_live"}>
        {(() => {
          const live = (g().blocks[0] as ViewLiveBlock).live;
          const chip = () =>
            chipMeta(props.chipLookup, props.seenIndex, LIVE_KEY);
          return (
            <div class={fullWidthTop(props.top)}>
              <ViewChip
                icon="play"
                label={live.title || "Live view"}
                live
                kindWord={chip().kindWord}
                meta={chip().meta}
                isNew={chip().isNew}
                onOpen={() => props.onOpenInView?.(LIVE_KEY)}
              />
            </div>
          );
        })()}
      </Match>
      {/* Guarded: an empty card would render a heading over nothing. */}
      <Match
        when={
          g().kind === "question" &&
          (g().blocks[0] as QuestionBlock).question.answers?.length
        }
      >
        <div class={fullWidthTop(props.top)}>
          <QuestionAnswerCard
            answers={(g().blocks[0] as QuestionBlock).question.answers ?? []}
          />
        </div>
      </Match>
      <Match when={g().kind === "thinking"}>
        <Branch
          edge={props.edge ?? LONE}
          trace={props.trace}
          lit={props.active}
        >
          <ReasoningBlock
            reasoning={(g().blocks[0] as ThinkingBlock).text}
            open={props.forceOpen}
            active={props.active}
            streaming={props.streaming}
          />
        </Branch>
      </Match>
      <Match when={g().kind === "tool"}>
        <Branch
          edge={props.edge ?? LONE}
          trace={props.trace}
          lit={props.active}
        >
          <Show
            when={isLaunch((g().blocks[0] as ToolBlock).tool) && directory}
            fallback={
              <ToolCallCard
                tool={(g().blocks[0] as ToolBlock).tool}
                open={props.forceOpen}
              />
            }
          >
            {(agents) => (
              <AgentLaunchRow
                tool={(g().blocks[0] as ToolBlock).tool}
                directory={agents()}
              />
            )}
          </Show>
        </Branch>
      </Match>
      <Match when={g().kind === "context"}>
        {/* Never lit: the trunk's light means running now, and an injection is instant. */}
        <Branch edge={props.edge ?? LONE} trace={props.trace} chassis>
          <ContextInjectionCard
            injection={(g().blocks[0] as ContextBlock).injection}
            open={props.forceOpen}
          />
        </Branch>
      </Match>
      <Match when={g().kind === "host_command"}>
        <Branch
          edge={props.edge ?? LONE}
          trace={props.trace}
          lit={props.active}
        >
          <HostCommandCard
            commands={(g().blocks as HostCommandBlock[]).map((b) => b.command)}
            open={props.forceOpen}
            onSubmit={props.onResolveHostCommands ?? noop}
          />
        </Branch>
      </Match>
    </Switch>
  );
}
