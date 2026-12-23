/**
 * Per-view availability, self-opening and waiting state. A source never fetches: it is
 * evaluated for unopened views, so polling would make a shut panel cost network.
 */

import type { TaskItem } from "~/lib/stream/events";
import type { BranchState, Subagent, ThreadChanges } from "../data";
import type { HostCommand, PlanDocument } from "../model";
import { asksOperator } from "../subagentRoster";
import type { SourceInventory } from "./sourceItems";
import { SURFACE_IDS, type SurfaceId } from "./surfaces";
import type { ViewItem } from "./viewItems";

export interface SurfaceSource {
  /** A view without content has no tab. */
  available: () => boolean;
  opensItself: () => boolean;
  /** Claimed once per conversation, so only a new key can reopen a closed view. */
  claimKey: () => string;
  /** Something in it can't go on without the operator. */
  needsOperator: () => boolean;
}

export interface SurfaceDeps {
  viewItems: () => ViewItem[];
  tasks: () => TaskItem[];
  plan: () => PlanDocument | null;
  branch: () => BranchState | null | undefined;
  changes: () => ThreadChanges | null | undefined;
  subagents: () => Subagent[];
  commands: () => HostCommand[];
  sources: () => SourceInventory;
  /** The thread has a live browser, or one that has just ended. */
  browser: () => boolean;
  /** The stream reported the agent starting that browser while the thread was open. */
  browserStarted: () => boolean;
}

const never = (): boolean => false;

/** A view that never opens itself. */
const quiet = (
  available: () => boolean,
  needsOperator: () => boolean = never,
): SurfaceSource => ({
  available,
  opensItself: never,
  claimKey: () => "",
  needsOperator,
});

export function createSurfaceSources(
  deps: SurfaceDeps,
): Record<SurfaceId, SurfaceSource> {
  const planPending = (): boolean => deps.plan()?.status === "pending";
  return {
    // Sub-agents' lists count: a thread that delegated everything has none of its own.
    tasks: quiet(
      () =>
        deps.tasks().length > 0 ||
        deps.subagents().some((s) => s.tasks.length > 0),
    ),
    // Keyed by revision: a resubmitted plan is a new arrival.
    plan: {
      available: () => deps.plan() !== null,
      opensItself: planPending,
      claimKey: () => `plan:${deps.plan()?.revision ?? 0}`,
      needsOperator: planPending,
    },
    // An agent that needs the operator interrupts through the dock over the composer.
    agents: quiet(
      () => deps.subagents().length > 0,
      () => deps.subagents().some(asksOperator),
    ),
    // A failed command already opened itself in the transcript.
    commands: quiet(() => deps.commands().length > 0),
    diff: quiet(
      () =>
        Boolean(deps.branch()) || (deps.changes()?.projects.length ?? 0) > 0,
    ),
    files: quiet(() => Boolean(deps.branch())),
    sources: quiet(() => deps.sources().items.length > 0),
    // A browser found on load stays quiet, so a panel closed over it is not reopened.
    browser: {
      ...quiet(() => deps.browser()),
      opensItself: () => deps.browserStarted(),
    },
    // The first thing a thread makes is usually what it was asked for.
    view: {
      ...quiet(() => deps.viewItems().length > 0),
      opensItself: () => true,
    },
  };
}

/** A view that may open itself, and what it opens over: once per key. */
export interface Arrival {
  id: SurfaceId;
  key: string;
}

/** Views that may open now, in tab order (most pressing first). */
export function arrivals(sources: Record<SurfaceId, SurfaceSource>): Arrival[] {
  return SURFACE_IDS.filter(
    (id) => sources[id].available() && sources[id].opensItself(),
  ).map((id) => ({ id, key: `${id}:${sources[id].claimKey()}` }));
}
