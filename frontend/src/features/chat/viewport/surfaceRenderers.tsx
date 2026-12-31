/** Every view is a thunk: Solid evaluates JSX eagerly, so a map of elements would build each
 *  view, and its resources, when the module is read. */

import { createMemo, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { StatusFlag, Text, type Tick } from "~/ui";
import { plural, relativeTime } from "~/lib/format";
import { BrowserSurface } from "../components/BrowserSurface";
import { ChangesSurface } from "../components/ChangesSurface";
import { CommandsSurface } from "../components/CommandsSurface";
import { FilesSurface } from "../components/FilesSurface";
import { PlanSurface, planStatusOf } from "../components/PlanSurface";
import { SourcesSurface } from "../components/SourcesSurface";
import { SubagentsSurface } from "../components/SubagentsSurface";
import { TasksSurface } from "../components/TasksSurface";
import { ViewportPanel } from "../components/ViewportPanel";
import { isLive } from "../data";
import { mainChat } from "../mainChat";
import { countLabel, rosterCounts } from "../subagentRoster";
import { flattenGroups, groupTasks } from "../taskGroups";
import { MARKED_TASKS, tasksAt, taskSummary, taskTicks } from "../taskItems";
import type { ChatViewport } from "../useChatViewport";
import { failedCount } from "./commandItems";
import type { SurfaceId } from "./surfaces";

export const SURFACE_RENDERERS: Record<
  SurfaceId,
  (viewport: ChatViewport) => JSX.Element
> = {
  tasks: (vp) => (
    <TasksSurface
      items={vp.tasks}
      subagents={vp.subagents}
      live={vp.sending()}
      speaker={vp.speaker()}
    />
  ),
  plan: (vp) => (
    <PlanSurface plan={vp.plan} speaker={vp.speaker()} live={vp.sending()} />
  ),
  agents: (vp) => <SubagentsSurface viewport={vp} />,
  commands: (vp) => (
    <CommandsSurface commands={vp.commands} speaker={vp.speaker()} />
  ),
  diff: (vp) => (
    <ChangesSurface
      conversationId={vp.conversationId}
      changes={vp.changes}
      branch={vp.branch}
      onChanged={vp.refetchChanges}
      speaker={vp.speaker()}
      fontStep={vp.state().fontStep}
      softWrap={vp.state().softWrap}
    />
  ),
  sources: (vp) => <SourcesSurface inventory={vp.sources} />,
  browser: (vp) => (
    <BrowserSurface
      conversationId={vp.conversationId}
      browser={vp.browser}
      speaker={vp.speaker()}
      onLocked={mainChat().refusedByLock}
    />
  ),
  files: (vp) => (
    <FilesSurface
      branch={vp.branch}
      fontStep={vp.state().fontStep}
      softWrap={vp.state().softWrap}
    />
  ),
  view: (vp) => (
    <ViewportPanel
      items={vp.items()}
      selectedKey={vp.viewState().pinnedKey}
      onSelect={vp.selectView}
      activeTab={vp.viewState().activeTab}
      onSelectTab={vp.requestTab}
      fontStep={vp.state().fontStep}
      onFontStep={(step) => vp.patch({ fontStep: step })}
      softWrap={vp.state().softWrap}
      onToggleWrap={() => vp.patch({ softWrap: !vp.state().softWrap })}
      fullscreen={vp.state().fullscreen}
      onToggleFullscreen={vp.toggleFullscreen}
      onKeeper={vp.toggleKeeper}
    />
  ),
};

/** The short figure on a view's tab. */
export interface SurfaceCount {
  text: string;
  /** Said in full for a screen reader, where the figure alone is ambiguous. */
  spoken: string;
  failed?: boolean;
  /** Drawn in place of `text` where the tab has room. */
  ticks?: Tick[];
}

const count = (n: number, noun: string): SurfaceCount | null =>
  n > 0 ? { text: String(n), spoken: plural(n, noun) } : null;

/** Null where a view has no figure worth a glance. */
export const SURFACE_COUNT: Record<
  SurfaceId,
  (viewport: ChatViewport) => SurfaceCount | null
> = {
  tasks: (vp) => {
    const items = flattenGroups(
      groupTasks(
        tasksAt(vp.tasks(), vp.sending()),
        vp.subagents().map((agent) => ({
          ...agent,
          tasks: tasksAt(agent.tasks, isLive(agent)),
        })),
      ),
    );
    const { done, total } = taskSummary(items);
    return total > 0
      ? {
          text: `${done}/${total}`,
          spoken: `${done} of ${total} done`,
          ticks: total <= MARKED_TASKS ? taskTicks(items) : undefined,
        }
      : null;
  },
  plan: () => null,
  agents: (vp) => {
    const counts = rosterCounts(vp.subagents());
    const live =
      counts.asking + counts.waiting + counts.working + counts.queued;
    return live > 0
      ? { text: String(live), spoken: countLabel(counts) }
      : count(vp.subagents().length, "finished sub-agent");
  },
  commands: (vp) => {
    const failed = failedCount(vp.commands());
    return failed > 0
      ? { text: `${failed} failed`, spoken: `${failed} failed`, failed: true }
      : count(vp.commands().length, "command");
  },
  diff: (vp) =>
    count(
      (vp.branch()?.filesChanged ?? 0) +
        (vp.changes()?.projects ?? []).reduce((n, p) => n + p.files.length, 0),
      "changed file",
    ),
  view: (vp) => {
    const unseen = vp.unseenCount();
    return unseen > 0
      ? { text: `${unseen} new`, spoken: `${unseen} new` }
      : null;
  },
  files: () => null,
  sources: (vp) => count(vp.sources().items.length, "source"),
  browser: () => null,
};

/** What a view's bar says beside its controls, for the views whose tab can't hold it.
 *  Undefined while it has nothing to say, which lets the bar go. */
export const SURFACE_META: Partial<
  Record<SurfaceId, (viewport: ChatViewport) => (() => JSX.Element) | undefined>
> = {
  plan: (vp) => () => {
    const status = createMemo(() => {
      const plan = vp.plan();
      return plan ? planStatusOf(plan.status) : null;
    });
    return (
      <Show when={status()}>
        {(s) => <StatusFlag status={s().tone}>{s().label}</StatusFlag>}
      </Show>
    );
  },
  // The counts are the list's: over one agent's view they would head the wrong thing.
  agents: (vp) =>
    vp.subagents().some((agent) => agent.id === vp.selectedAgent())
      ? undefined
      : () => (
          <Text variant="micro" tone="dim">
            {countLabel(rosterCounts(vp.subagents()))}
          </Text>
        ),
  // Both figures: five pages off one site are different evidence from five sites agreeing.
  sources: (vp) => () => {
    const figures = (): string => {
      const { items, originCount, newestRetrieval } = vp.sources();
      return [
        plural(items.length, "source"),
        plural(originCount, "origin"),
        newestRetrieval && `last read ${relativeTime(newestRetrieval)}`,
      ]
        .filter(Boolean)
        .join(" · ");
    };
    return (
      <Text variant="micro" tone="dim" class="tabular-nums">
        {figures()}
      </Text>
    );
  },
};
