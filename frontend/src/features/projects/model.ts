/** The projects seam. The store owns the wire types and every call. */

export type { Project, ProjectRepo } from "~/lib/stores/projects";

/** What deleting a project does, for every place that confirms it. */
export const DELETE_PROJECT_DETAIL =
  "The folder on disk isn't touched. Its threads, tasks and indexed folders are kept, with no project. Its worktrees are forgotten, and changes Talos made in the folder can no longer be put back.";
