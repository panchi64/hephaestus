/**
 * The project the next new thread is filed under. Outside the chat room because the rail
 * and the folder chooser set it too. While a new thread is open the thread route keeps it
 * in the history entry, so a reload restores it, and clears it when that thread is left.
 */

import { createSignal } from "solid-js";

const [stagedProjectId, setStagedProjectId] = createSignal<string | undefined>(
  undefined,
);

export { stagedProjectId, setStagedProjectId };
