/**
 * What each view of the side panel has: whether it is offered at all, whether it may open
 * a shut panel by itself, and whether it is waiting on the operator.
 *
 * A source reads accessors the room already holds and never fetches: availability is
 * evaluated for views nobody has opened, so a source that polled would make a shut panel
 * cost network.
 */

import type { TaskItem } from "~/lib/stream/events";
import type { BranchState, Subagent, ThreadChanges } from "../data";
import type { HostCommand, PlanDocument } from "../model";
import { asksOperator } from "../subagentRoster";
import type { SourceInventory } from "./sourceItems";
import { SURFACE_IDS, type SurfaceId } from "./surfaces";
import type { ViewItem } from "./viewItems";

export interface SurfaceSource {
  /** Whether the view has content. One that does not has no tab. */
  available: () => boolean;
  /** Whether it may put itself on screen right now. */
  opensItself: () => boolean;
  /** What makes this arrival distinct from the last. Each key is claimed once per
   *  conversation, so a view can't reopen itself after a manual close, while a new
   *  arrival earns a fresh claim. A constant key means once per thread. */
  claimKey: () => string;
  /** Whether something in it can't go on without the operator. */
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

/** A view that is there when the operator wants it and never interrupts. */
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
    // Keyed by revision, so a plan resubmitted after feedback is a new arrival.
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

/** The views that may open themselves right now, most pressing first: tab order is by how
 *  much each can be waiting on the operator. `claim` answers true once per key. */
export function arrivalClaims(
  sources: Record<SurfaceId, SurfaceSource>,
  claim: (key: string) => boolean,
): SurfaceId[] {
  return SURFACE_IDS.filter((id) => {
    const source = sources[id];
    return (
      source.available() &&
      source.opensItself() &&
      claim(`${id}:${source.claimKey()}`)
    );
  });
}
