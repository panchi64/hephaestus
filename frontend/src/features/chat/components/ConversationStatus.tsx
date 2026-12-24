import { createMemo, createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { cx, StatusCell, TickStrip } from "~/ui";
import type { TaskItem } from "~/lib/stream";
import type { ContextUsage, ConversationStats } from "../model";
import {
  openStatsDialog,
  StatsDialog,
  statsDialog,
} from "~/features/observability";
import { ContextBar } from "./ContextBar";
import { MARKED_TASKS, tasksAt, taskSummary, taskTicks } from "../taskItems";
import { TaskRows } from "./TaskRows";

export interface ConversationStatusProps {
  conversationId: () => string | null;
  stats: () => ConversationStats | null | undefined;
  usage: () => ContextUsage | null;
  /** The agent's task list for this thread (backend-owned, read-only). */
  tasks: () => TaskItem[];
  /** The thread's turn is running, so a task marked as running is being worked on. */
  live: () => boolean;
  /** The run streaming into this thread, or null. */
  liveRunId: () => string | null;
  /** Ticks when a grant may have changed, so the stats dialog's grants row refetches. */
  grantsRevalidate: () => unknown;
}

export interface ConversationStatus {
  /** The status bar's trailing cells: `Tasks x/y` · `Stats` · the context bar. */
  items: () => JSX.Element;
  /** The cells the bar drops at its narrowest, for the menu behind `more`. */
  narrowItems: () => JSX.Element;
  /** The task rows `Tasks` discloses, for the top of the composer's dock. */
  taskRows: () => JSX.Element;
}

/** In the bar until the composer is at its narrowest. */
const BAR_ONLY = "@max-composer-narrow/composer:hidden";
/** Out of the bar at every width. The menu is drawn outside the composer, so its copy never
 *  matches this query and shows. */
const MENU_ONLY = "@min-[0px]/composer:hidden";

/** Returns functions, not nodes: the status row unmounts with the Composer while a run is
 *  parked and is mounted afresh afterwards. */
export function createConversationStatus(
  props: ConversationStatusProps,
): ConversationStatus {
  const [tasksOpen, setTasksOpen] = createSignal(false);
  const tasks = createMemo(() => tasksAt(props.tasks(), props.live()));
  const summary = createMemo(() => taskSummary(tasks()));
  const marked = () => summary().total <= MARKED_TASKS;
  const hasTasks = () => props.tasks().length > 0;

  const tasksCell = (visibility: string): JSX.Element => (
    <Show when={hasTasks()}>
      <StatusCell
        active={tasksOpen()}
        aria-expanded={tasksOpen() ? "true" : "false"}
        aria-label={`${tasksOpen() ? "Hide" : "Show"} the tasks, ${summary().done} of ${summary().total} done`}
        onClick={() => setTasksOpen((v) => !v)}
        class={cx("gap-2 tabular-nums", visibility)}
      >
        {/* A narrow composer keeps the count, tinted info while a task runs. */}
        <span class="@max-composer-tight/composer:hidden">Tasks</span>
        <Show when={marked()}>
          <TickStrip
            shape="square"
            ticks={taskTicks(tasks())}
            aria-label={`${summary().done} of ${summary().total} done`}
            class="@max-composer-tight/composer:hidden"
          />
        </Show>
        <span
          class={cx(
            summary().active && "text-info",
            marked() && "@min-composer-tight/composer:hidden",
          )}
        >
          {summary().done}/{summary().total}
        </span>
      </StatusCell>
    </Show>
  );

  // Offered once there is anything behind it: figures, or a saved thread whose settings and
  // turns the dialog holds.
  const statsCell = (visibility: string): JSX.Element => (
    <Show
      when={props.conversationId() !== null || (props.stats()?.steps ?? 0) > 0}
    >
      <StatusCell
        active={statsDialog() !== null}
        aria-haspopup="dialog"
        aria-label="Thread stats, traces and settings"
        onClick={() => openStatsDialog("overview")}
        class={visibility}
      >
        Stats
      </StatusCell>
    </Show>
  );

  const items = (): JSX.Element => (
    <>
      {tasksCell(BAR_ONLY)}
      {statsCell(BAR_ONLY)}
      <StatsDialog
        conversationId={props.conversationId}
        stats={props.stats}
        liveRunId={props.liveRunId}
        grantsRevalidate={props.grantsRevalidate}
      />

      {/* Only once a run has reported: an unknown window is the send gate's to explain. */}
      <Show when={props.usage()}>
        {(usage) => (
          <ContextBar
            usage={usage()}
            lastRequest={props.stats()?.lastRequest}
            // A phone's strip has no room for it beside Queue and Stop & correct.
            class={props.live() ? "@max-sm/composer:hidden" : undefined}
          />
        )}
      </Show>
    </>
  );

  // Mounted at the top of the sticky dock, above the composer, so opening the list grows
  // the dock instead of scrolling the transcript out from under it.
  const taskRows = (): JSX.Element => (
    <Show when={tasksOpen() && hasTasks()}>
      <div class="pb-2">
        <TaskRows items={tasks} />
      </div>
    </Show>
  );

  const narrowItems = (): JSX.Element => (
    <>
      {tasksCell(MENU_ONLY)}
      {statsCell(MENU_ONLY)}
    </>
  );

  return { items, narrowItems, taskRows };
}
