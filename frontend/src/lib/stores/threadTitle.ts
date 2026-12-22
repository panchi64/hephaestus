import { createSignal } from "solid-js";

/** What the tab calls the chat page's thread, or null for the page's own name. The thread
 *  route writes it and clears it when the workspace locks, so no title outlives the shell. */
const [threadTitle, setThreadTitle] = createSignal<string | null>(null, {
  // Cleared from the route's cleanup.
  ownedWrite: true,
});

export { threadTitle, setThreadTitle };
