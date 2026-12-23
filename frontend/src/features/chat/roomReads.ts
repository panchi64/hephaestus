/** Whether the composer's model and project could be read at all. Its controls never wait on
 *  either, so a failed first read would otherwise look like none being set. */

import type { Accessor } from "solid-js";
import { createSettled, type Settled } from "~/lib/settled";
import {
  refreshEndpoints,
  refreshRoles,
  rolesListing,
  useRoles,
} from "~/lib/stores/models";
import {
  projectsListing,
  refreshProjects,
  useProjects,
} from "~/lib/stores/projects";
import { errorText } from "~/ui";

export interface RoomReads {
  /** Why the chat model is unknown, or undefined when it is known or still being read. */
  model: Accessor<string | undefined>;
  /** The same for the projects. */
  projects: Accessor<string | undefined>;
  retry: () => void;
}

/** Call inside a reactive root. */
export function createRoomReads(): RoomReads {
  const roles = createSettled(useRoles());
  const projects = createSettled(useProjects());
  // A later read that fails leaves the last answer standing, and that is what is shown.
  const why = (read: Settled<unknown>, held: unknown): string | undefined =>
    read.failed() && held === undefined ? errorText(read.error()) : undefined;
  return {
    model: () => why(roles, rolesListing()),
    projects: () => why(projects, projectsListing()),
    retry: () => {
      refreshRoles();
      refreshEndpoints();
      refreshProjects();
    },
  };
}

/** What could not be read, as an error's first line: `Couldn't read your model and projects`. */
export function unreadLine(reads: RoomReads): string | undefined {
  const parts = [
    reads.model() !== undefined && "chat model",
    reads.projects() !== undefined && "projects",
  ].filter(Boolean);
  return parts.length ? `Couldn't read your ${parts.join(" and ")}` : undefined;
}
