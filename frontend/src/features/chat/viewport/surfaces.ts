/**
 * What the side panel can show, as data: one row per view, in tab order.
 *
 * `SurfaceId` is derived from this array, so a row without a renderer
 * (`surfaceRenderers.tsx`) or a source (`surfaceSources.ts`) is a compile error.
 */

import type { IconName } from "~/ui";

export interface SurfaceSpec {
  id: string;
  label: string;
  icon: IconName;
}

/** Ordered by how much each can be waiting on the operator, which is also what decides
 *  the view a thread opens on when it has no remembered one. */
export const SURFACES = [
  { id: "tasks", label: "Tasks", icon: "tasks" },
  { id: "plan", label: "Plan", icon: "route" },
  { id: "agents", label: "Sub-agents", icon: "agents" },
  { id: "commands", label: "Commands", icon: "terminal" },
  { id: "diff", label: "Changes", icon: "diff" },
  { id: "view", label: "View", icon: "artifact" },
  { id: "files", label: "Files", icon: "folder" },
  { id: "sources", label: "Sources", icon: "globe" },
  { id: "browser", label: "Browser", icon: "browser" },
] as const satisfies readonly SurfaceSpec[];

export type SurfaceId = (typeof SURFACES)[number]["id"];

export const SURFACE_IDS: readonly SurfaceId[] = SURFACES.map((s) => s.id);

const SURFACE_BY_ID = Object.fromEntries(
  SURFACES.map((s) => [s.id, s]),
) as Record<SurfaceId, SurfaceSpec>;

export const surfaceSpec = (id: SurfaceId): SurfaceSpec => SURFACE_BY_ID[id];

/** Whether the registry has a view by this id; narrows a persisted string. */
export const isSurfaceId = (id: unknown): id is SurfaceId =>
  typeof id === "string" && Object.hasOwn(SURFACE_BY_ID, id);
