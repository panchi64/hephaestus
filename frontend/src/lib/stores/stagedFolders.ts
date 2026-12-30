/**
 * The folders the open new thread will be given when its first message is sent. The thread
 * route clears them when that thread is left. In memory only: a path names the operator's own
 * files, so it isn't kept in the browser's history the way the staged project's id is.
 */

import { createSignal } from "solid-js";

export interface StagedFolder {
  path: string;
  name: string;
  writable: boolean;
}

const [stagedFolders, setStagedFolders] = createSignal<readonly StagedFolder[]>(
  [],
);

export { stagedFolders, setStagedFolders };
